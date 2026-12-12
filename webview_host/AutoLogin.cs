using System;
using System.IO;
using System.Threading.Tasks;

namespace DormElectricity {
    internal sealed partial class Host {
        private const string LoginPage = Sso + "/login?service=";
        private const string Service = StartPage + "j_spring_cas_security_check";
        private bool allowLogin, loginRequested;

        private static bool IsLoginPage(string url) {
            return url.StartsWith(LoginPage, StringComparison.Ordinal) &&
                Uri.UnescapeDataString(url.Substring(LoginPage.Length)) == Service;
        }

        private bool OnLoginDocument(string key, string doc) {
            return !quitting && !interactive && !catalog && !reportedLogin &&
                Current(key, doc) && documentOrigin == Sso;
        }

        private bool CanLogin(string key, string doc) {
            return allowLogin && OnLoginDocument(key, doc) && IsLoginPage(Browser.Source);
        }

        // ExecuteScriptAsync can race with navigation. Require the same top-level
        // document inside the script as well as on the native side. The script
        // independently checks the service target and the account form.
        private Task<string> LoginStep(string doc, string arguments) {
            string script;
            using (var reader = new StreamReader(typeof(Host).Assembly.GetManifestResourceStream("CampusLogin.js")))
                script = reader.ReadToEnd();
            string expression = "(()=>{if(window!==top||location.href!==" + json.Serialize(Browser.Source) +
                "||window.__ecnuDormDocument?.id!==" + json.Serialize(doc) +
                "||window.__ecnuDormBlocked===true)return 'manual';return (" + script + "\n)(" + arguments + ");})()";
            return Browser.ExecuteScriptAsync(expression);
        }

        private async Task CheckLogin(string key, string doc) {
            // Allow cached SSO redirects and the school's tab restoration to finish.
            await Task.Delay(1200);
            bool ready = false;
            for (int i = 0; i < 18 && CanLogin(key, doc) && !loginRequested; ++i) {
                string status = await LoginStep(doc, "'',''");
                if (!CanLogin(key, doc) || status == "\"manual\"") break;
                if (status == "\"ready\"" && ready) {
                    // Only the desktop may acknowledge this request. It persists a
                    // retry lock before the host obtains the password, even on crash.
                    loginRequested = true;
                    Emit(new { @event = "login_ready", token, document, origin = Sso });
                    await Task.Delay(20000);
                    break;
                }
                ready = status == "\"ready\"";
                await Task.Delay(ready ? 700 : 450);
            }
            if (OnLoginDocument(key, doc)) LoginRequired();
        }

        // Called once per job, never from a web message or an interactive view.
        private async Task FillLogin(string key, string doc) {
            try {
                string student, password;
                if (!CampusCredential.TryRead(profile, out student, out password)) { LoginRequired(); return; }
                var fill = LoginStep(doc, json.Serialize(student) + "," + json.Serialize(password));
                student = password = null;
                string status = await fill;
                if (!OnLoginDocument(key, doc)) return;
                if (status == "\"filled\"") {
                    await Task.Delay(350); // allow account-form input handlers to update
                    if (!OnLoginDocument(key, doc)) return;
                    if (IsLoginPage(Browser.Source) && await LoginStep(doc, "'','',true") == "\"submitted\"") return;
                }
            } catch (Exception) {
                // Never surface script source, credential data or page errors.
            }
            if (OnLoginDocument(key, doc)) LoginRequired();
        }
    }
}
