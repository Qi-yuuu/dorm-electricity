using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace DormElectricity {
    using JsonObject = Dictionary<string, object>;

    internal static class Program {
        [STAThread]
        private static void Main(string[] args) {
            if (args.Length != 2 || args[0] != "--profile" || !Path.IsPathRooted(args[1])) return;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var host = new Host(Path.GetFullPath(args[1]))) {
                host.Start();
                Application.Run();
            }
        }
    }

    internal sealed partial class Host : Form {
        private const string Portal = "https://epay.ecnu.edu.cn";
        private const string Sso = "https://sso.ecnu.edu.cn";
        private const string StartPage = Portal + "/epaycas/";
        private static readonly string DelayNotice =
            "友情提醒：购电（水）会有数分钟到一小时不等的到账延迟，请关注房间剩余电（水）量，提前购买。".Normalize(NormalizationForm.FormKC);
        private const string MissingRuntime = "无法启动独立登录窗口，请安装或修复 Microsoft Edge WebView2 Runtime。";
        private readonly string profile;
        private readonly WebView2 view = new WebView2();
        private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 500000 };
        private readonly StreamWriter output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        private readonly Queue<JsonObject> commands = new Queue<JsonObject>();
        private bool draining, quitting, interactive, firstNavigation, reportedLogin;
        private bool catalog, catalogForm;
        private int optionsRequest;
        private string token, document, documentOrigin, guard;
        private ulong navigation;
        private int noticeRequest;
        private DateTime noticeUntil;
        private string approvedEntryNotice;
        private Action dismissDialog;
        private CoreWebView2 Browser { get { return view.CoreWebView2; } }

        public Host(string profile) {
            this.profile = profile;
            Text = "华东师大宿舍电量 · 校园登录";
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(840, 680);
            MinimumSize = new Size(540, 420);
            view.Dock = DockStyle.Fill;
            Controls.Add(view);
            FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (quitting) return;
                if (e.CloseReason == CloseReason.WindowsShutDown || e.CloseReason == CloseReason.ApplicationExitCall) {
                    ExitHost();
                    return;
                }
                e.Cancel = true;
                string previous = token;
                Idle();
                if (previous != null) Emit(new { @event = "closed", token = previous });
            };
        }

        public void Start() {
            // Create handles on the STA without showing a blank startup window.
            IntPtr formHandle = Handle;
            IntPtr viewHandle = view.Handle;
            BeginInvoke(new Action(Initialize));
        }

        private async void Initialize() {
            try {
                var env = await CoreWebView2Environment.CreateAsync(null, profile);
                if (!String.Equals(Path.GetFullPath(env.UserDataFolder).TrimEnd('\\'),
                                   profile.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)) {
                    Fail("系统指定了其他浏览器数据目录，无法使用本程序的独立登录资料。");
                    ExitHost();
                    return;
                }
                await view.EnsureCoreWebView2Async(env);
                var core = Browser;
                core.Settings.AreHostObjectsAllowed = false;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.AreDefaultScriptDialogsEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsPasswordAutosaveEnabled = false;
                core.Settings.IsGeneralAutofillEnabled = false;
                core.NavigationStarting += NavigationStarting;
                core.DOMContentLoaded += DocumentLoaded;
                core.NavigationCompleted += delegate(object s, CoreWebView2NavigationCompletedEventArgs e) {
                    if (token != null && e.NavigationId == navigation && !e.IsSuccess &&
                        e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                        Fail("学校页面未能加载，请检查网络后重试。");
                };
                core.WebMessageReceived += MessageReceived;
                core.ScriptDialogOpening += ScriptDialog;
                core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e) {
                    e.Handled = true;
                    if (token != null && IsSchool(e.Uri)) core.Navigate(e.Uri);
                };
                core.LaunchingExternalUriScheme += delegate(object s, CoreWebView2LaunchingExternalUriSchemeEventArgs e) { e.Cancel = true; };
                core.DownloadStarting += delegate(object s, CoreWebView2DownloadStartingEventArgs e) { e.Cancel = true; };
                core.ProcessFailed += delegate(object s, CoreWebView2ProcessFailedEventArgs e) {
                    if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                        e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) {
                        Fail("独立浏览器已结束，请重新查询。");
                        ExitHost();
                    }
                };
                Emit(new { @event = "ready" });
                var reader = new Thread(ReadInput) { IsBackground = true };
                reader.Start();
            } catch (Exception) {
                Fail(MissingRuntime);
                ExitHost();
            }
        }

        private void Emit(object data) {
            try { output.WriteLine(json.Serialize(data)); }
            catch (IOException) { ExitHost(); }
        }
        private void Fail(string message) { Emit(new { @event = "error", token, message }); }
        private void ExitHost() {
            if (quitting) return;
            quitting = true;
            if (dismissDialog != null) dismissDialog();
            Application.ExitThread();
        }

        private void ReadInput() {
            var decoder = new JavaScriptSerializer { MaxJsonLength = 500000 };
            try {
                using (var reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false))) {
                    string line;
                    while ((line = reader.ReadLine()) != null) {
                        if (line.Length > 500000) continue;
                        JsonObject command;
                        try { command = decoder.Deserialize<JsonObject>(line); }
                        catch (ArgumentException) { continue; }
                        catch (InvalidOperationException) { continue; }
                        if (command != null) BeginInvoke(new Action<JsonObject>(Enqueue), command);
                    }
                }
            } catch (IOException) { }
            catch (InvalidOperationException) { return; }
            try { BeginInvoke(new Action(ExitHost)); } catch (InvalidOperationException) { }
        }
        private async void Enqueue(JsonObject command) {
            // A pending page script may be waiting on a dialog. Cancellation
            // must release its deferral before that script can return.
            string op = Str(command,"op");
            if (op == "quit") { ExitHost(); return; }
            if (op == "idle" && token != null && token == Str(command,"token")) { Idle(); return; }
            commands.Enqueue(command);
            if (draining) return;
            draining = true;
            try {
                while (!quitting && commands.Count > 0) {
                    var next = commands.Dequeue();
                    try { await Command(next); }
                    catch (Exception) { if (!quitting) Fail("独立浏览器操作失败，请重新查询。"); }
                }
            } finally { draining = false; }
        }
        private static string Str(JsonObject obj, string key) {
            object val;
            return obj.TryGetValue(key, out val) ? val as string : null;
        }
        private static bool Flag(JsonObject obj, string key) {
            object val;
            return obj.TryGetValue(key, out val) && val is bool && (bool)val;
        }
        private static int Number(JsonObject obj, string key) {
            object val;
            return obj.TryGetValue(key, out val) && val is int ? (int)val : 0;
        }
        private static string[] Labels(JsonObject obj, string key, int min, int max, bool unique) {
            object raw;
            if (!obj.TryGetValue(key, out raw)) return null;
            var list = raw as System.Collections.IList;
            if (list == null || list.Count < min || list.Count > max) return null;
            var labels = new List<string>();
            foreach (object element in list) {
                string s = element as string;
                if (String.IsNullOrWhiteSpace(s) || s.Length > 80 || s.Trim() != s ||
                    Regex.IsMatch(s, @"\p{Cc}") || Regex.IsMatch(Regex.Replace(s, @"\s+", ""),
                        @"\A(?:请选择.*|[-—]+|选择(?:缴费)?(?:区域|楼栋|楼层|房间))\z") ||
                    (unique && labels.Contains(s))) return null;
                labels.Add(s);
            }
            return labels.ToArray();
        }
        private static string Origin(string url) {
            Uri uri;
            if (!Uri.TryCreate(url, UriKind.Absolute, out uri) || uri.Scheme != "https" ||
                !uri.IsDefaultPort || uri.UserInfo.Length != 0) return null;
            return "https://" + uri.IdnHost.ToLowerInvariant();
        }
        private static bool IsSchool(string url) {
            string origin = Origin(url);
            return origin == "https://ecnu.edu.cn" ||
                (origin != null && origin.EndsWith(".ecnu.edu.cn", StringComparison.Ordinal));
        }
        private bool Current(string key, string doc) {
            return key != null && key == token && doc != null && doc == document &&
                (documentOrigin == Portal || documentOrigin == Sso) && Origin(Browser.Source) == documentOrigin;
        }
        private void Idle() {
            token = null; document = null; documentOrigin = null; navigation = 0;
            allowLogin = loginRequested = false;
            catalog = catalogForm = false; optionsRequest = 0;
            noticeRequest = 0; noticeUntil = DateTime.MinValue;
            if (dismissDialog != null) dismissDialog();
            Hide();
            if (Browser != null) { Browser.Stop(); Browser.Navigate("about:blank"); }
        }

        private async Task Command(JsonObject cmd) {
            string op = Str(cmd, "op"), key = Str(cmd,"token"), doc = Str(cmd,"document");
            if (op == "quit") { ExitHost(); return; }
            if (op == "start" && !String.IsNullOrWhiteSpace(key)) {
                if (token != null) return;
                token = key; interactive = Flag(cmd, "interactive"); reportedLogin = false;
                catalog = Flag(cmd, "catalog"); catalogForm = false; optionsRequest = 0;
                allowLogin = !interactive && !catalog && Flag(cmd, "autoLogin");
                loginRequested = false;
                if (catalog && !interactive) { Fail("请在设置中手动加载寝室选项。"); Idle(); return; }
                document = null; documentOrigin = null; navigation = 0; firstNavigation = true;
                noticeRequest = 0; noticeUntil = DateTime.MinValue;
                if (interactive && guard != null) {
                    Browser.RemoveScriptToExecuteOnDocumentCreated(guard); guard = null;
                } else if (!interactive && guard == null) {
                    guard = await Browser.AddScriptToExecuteOnDocumentCreatedAsync(PasskeyGuard);
                }
                if (token != key) return;
                if (interactive && !catalog) { WindowState = FormWindowState.Normal; Show(); Activate(); view.Focus(); }
                else { Hide(); }
                Browser.Navigate(StartPage);
                return;
            }
            if (key == null || key != token) return;
            if (op == "idle") { Idle(); return; }
            if (!Current(key, doc)) return;
            if (op == "login") {
                if (loginRequested && CanLogin(key, doc)) {
                    allowLogin = false;
                    await FillLogin(key, doc);
                }
            } else if (op == "eval") {
                string script = Str(cmd, "script");
                if (String.IsNullOrEmpty(script)) return;
                string body = "(function(){const d=window.__ecnuDormDocument;" +
                    "if(!d||d.id!==" + json.Serialize(doc) + "||location.origin!==" + json.Serialize(documentOrigin) + ")return;" +
                    "(function(post){" + script + "\n})(function(data){if(data && typeof data==='object') {" +
                    "chrome.webview.postMessage({document:d.id,data:Object.assign({},data,{document:d.id})});}});})()";
                await Browser.ExecuteScriptAsync(body);
            } else if (op == "reply") {
                int request = Number(cmd, "request");
                if (request <= 0) return;
                bool ok = Flag(cmd, "ok");
                if (request == noticeRequest) {
                    noticeRequest = 0;
                    if (ok) noticeUntil = DateTime.UtcNow.AddSeconds(12);
                    catalogForm = catalog && ok;
                }
                if (catalog && request == optionsRequest) {
                    optionsRequest = 0;
                    var path = Labels(cmd, "path", 1, 3, false);
                    if (ok && (path == null || !catalogForm || documentOrigin != Portal)) {
                        Fail("请选择学校提供的寝室选项。");
                        return;
                    }
                    Browser.PostWebMessageAsJson(json.Serialize(new {token, document, request, ok, path}));
                    return;
                }
                Browser.PostWebMessageAsJson(json.Serialize(new {token, document, request, ok}));
            }
        }

        private void NavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e) {
            if (e.Uri == "about:blank") { if (token != null) e.Cancel = true; return; }
            if (token == null || !IsSchool(e.Uri) || (firstNavigation && e.Uri != StartPage)) {
                e.Cancel = true;
                if (token != null && !IsSchool(e.Uri)) Fail("学校页面跳转到了不支持的站点，查询已停止。");
                return;
            }
            firstNavigation = false; navigation = e.NavigationId;
            document = null; documentOrigin = null; noticeRequest = 0;
            optionsRequest = 0;
            // Only the school sign-in stage needs a visible window. The desktop
            // owns the choice controls while we read the portal's live lists.
            if (catalog) {
                if (Origin(e.Uri) == Portal) Hide();
                else if (!Visible) { WindowState = FormWindowState.Normal; Show(); Activate(); view.Focus(); }
            }
            if (Origin(e.Uri) != Portal) noticeUntil = DateTime.MinValue;
            if (dismissDialog != null) dismissDialog();
        }
        private async void DocumentLoaded(object sender, CoreWebView2DOMContentLoadedEventArgs e) {
            string origin = Origin(Browser.Source), key = token;
            if (key == null || e.NavigationId != navigation || (origin != Portal && origin != Sso)) return;
            string doc = Guid.NewGuid().ToString("N");
            string marker = "(()=>{if(location.origin!==" + json.Serialize(origin) + ")return null;" +
                "Object.defineProperty(window,'__ecnuDormDocument',{value:{id:" + json.Serialize(doc) + "}});" +
                "return window.__ecnuDormBlocked===true;})()";
            try {
                string result = await Browser.ExecuteScriptAsync(marker);
                if (key != token || e.NavigationId != navigation || Origin(Browser.Source) != origin ||
                    (result != "false" && result != "true")) return;
                document = doc; documentOrigin = origin;
                if (result == "true" && !interactive) { LoginRequired(); return; }
                if (!interactive && origin == Sso && (allowLogin || loginRequested)) {
                    await CheckLogin(key, doc);
                    return;
                }
                Emit(new { @event = "document", token, document, origin });
            } catch (Exception) { if (key == token && e.NavigationId == navigation) Fail("无法读取当前学校页面，请重试。"); }
        }
        private void LoginRequired() {
            if (reportedLogin || token == null || interactive) return;
            reportedLogin = true;
            Emit(new { @event = "login_required", token });
        }
        private void MessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e) {
            if (token == null || document == null || Origin(e.Source) != documentOrigin) return;
            try {
                string raw = e.WebMessageAsJson;
                if (raw.Length > (catalog ? 131072 : 32768)) return;
                var envelope = json.Deserialize<JsonObject>(raw);
                if (envelope == null || !Current(token, Str(envelope,"document"))) return;
                if (Flag(envelope,"blocked") && !interactive) { LoginRequired(); return; }
                object value;
                if (!envelope.TryGetValue("data",out value)) return;
                var data = value as JsonObject;
                if (data == null || Str(data,"token") != token || Str(data,"document") != document) return;
                string type = Str(data,"type");
                if (type == "login_required" && !interactive) { LoginRequired(); return; }
                int request = Number(data,"request");
                if (request <= 0) return;
                var safe = new JsonObject { {"token",token}, {"document",document}, {"request",request}, {"type",type} };
                if (type == "phase" && documentOrigin == Portal) {
                    string phase = Str(data,"phase");
                    if (phase != "type" && phase != "form" && phase != "read") return;
                    if (catalog && (phase == "read" || catalogForm)) return;
                    safe["phase"] = phase;
                    noticeUntil = DateTime.MinValue;
                    noticeRequest = phase == "form" ? request : 0;
                } else if (type == "options" && documentOrigin == Portal && interactive &&
                           catalog && catalogForm && optionsRequest == 0) {
                    var path = Labels(data, "path", 0, 3, false);
                    var options = Labels(data, "options", 1, 256, true);
                    if (path == null || options == null) {
                        Fail("学校返回的寝室选项无效，请重新加载。");
                        return;
                    }
                    safe["path"] = path;
                    safe["options"] = options;
                    optionsRequest = request;
                } else if (type == "result" && documentOrigin == Portal && !catalog) {
                    string reading = Str(data,"value") ?? "";
                    if (!Regex.IsMatch(reading, @"\A-?[0-9]{1,10}(?:\.[0-9]{1,8})?\z")) return;
                    safe["value"] = reading;
                } else if (type == "error") {
                    string error = Str(data,"message") ?? "";
                    safe["message"] = Regex.IsMatch(error, @"\A[\u3400-\u9fff，。！？、“”‘’（）]{1,160}\z")
                        ? error : "学校页面未能完成查询，请重试。";
                } else { return; }
                Emit(new { @event = "message", token, document, origin = documentOrigin, data = safe });
            } catch (ArgumentException) { }
            catch (InvalidOperationException) { }
        }

        private void ScriptDialog(object sender, CoreWebView2ScriptDialogOpeningEventArgs e) {
            if (token == null) return;
            string origin = Origin(e.Uri);
            bool sameSite = origin != null && origin == Origin(Browser.Source);
            bool armed = sameSite && origin == Portal && DateTime.UtcNow <= noticeUntil;
            noticeUntil = DateTime.MinValue;
            string s = e.Message ?? "";
            string text;
            try { text = s.Normalize(NormalizationForm.FormKC); }
            catch (ArgumentException) { StopForDialog("学校页面提示包含无法识别的文字，本次查询已停止。"); return; }
            bool failed = Regex.IsMatch(text, "失败|错误|异常|无权限|权限不足|无权访问|余额不足|身份失效|认证过期|登录失效|登录过期|未登录|操作被拒|系统繁忙");
            bool financial = Regex.IsMatch(text, @"金额|[¥￥]\s*\d|\d[\d.,]*\s*(?:元|块钱)|订单|扣款|扣费|实付|应付|应缴|收款|支付密码|交易密码|验证码|绑定|解绑|(?:支付|付款|充值|缴费|购电|购买)(?:成功|完成|款项|交易)");
            bool canRead = sameSite && (origin == Portal || origin == Sso) && interactive && Visible;
            string context = !sameSite ? "页面来源与当前学校页面不符" :
                origin == Sso ? "校园统一认证页面" : origin == Portal ?
                (armed ? "进入用电缴费表单时" : "缴费页面在查询须知时段之外") : "校园跳转页面";

            if (e.Kind == CoreWebView2ScriptDialogKind.Alert) {
                // An alert has no accept/cancel result. The page resumes when
                // the event (or its deferral for a visible notice) completes.
                if (armed && !failed && !financial) return;
                if (!armed && canRead && !failed && !financial) {
                    ShowNotice(e, "学校页面提示", "学校页面显示了以下原文。", false, delegate(bool ignored) {});
                    return;
                }
                ExplainAndStop(e, canRead, context + (failed ? "出现了失败或登录异常提示，请手动核查。" :
                    financial ? "出现了金额、交易或账户操作提示，本次查询已停止。" :
                    "出现了额外通知。请点“立即查询”查看学校原文。"));
                return;
            }
            if (e.Kind != CoreWebView2ScriptDialogKind.Confirm) {
                ExplainAndStop(e, canRead, context + "要求输入内容或确认离开，本次查询已停止。");
                return;
            }
            if (!armed) {
                ExplainAndStop(e, canRead, context + "要求额外确认，本次查询已停止。");
                return;
            }
            // The entry reminder mentions purchasing twice. Allow only the
            // complete notice, before applying the general transaction filter.
            if (Regex.Replace(text, @"\s+", "") == DelayNotice) {
                e.Accept();
                return;
            }
            bool action = financial || Regex.IsMatch(text, @"支付|付款|购买|购电|买电|销户|注销|开通|授权|续费|退费|退款|转[账帐]|划款|汇款|代扣|消费|密码|充值码|(?:确认|确定|是否|立即|提交|办理|同意|前往).{0,16}(?:充值|缴费)");
            if (failed || action || String.IsNullOrWhiteSpace(s) || s.Length > 1200) {
                ExplainAndStop(e, canRead, "用电缴费页面要求确认异常、交易或其他账户操作，本次查询已停止。");
                return;
            }
            if (s == approvedEntryNotice || Regex.IsMatch(text, @"(?:电量|数据|充值|缴费|电表).*(?:延迟|滞后)|核对.*(?:房间|宿舍)|宿舍.*(?:房间|用电)|用电系统|用电缴费.*(?:提示|须知)")) {
                e.Accept();
                return;
            }
            if (!canRead) {
                StopForDialog("用电缴费页面出现新的查询须知。请点“立即查询”，核对学校原文后选择是否继续。");
                return;
            }
            ShowNotice(e, "核对用电查询须知", "请核对学校原文。只有在这确实是进入电量查询表单的须知时才选“是”。本次运行会记住相同的须知。", true, delegate(bool yes) {
                if (yes) { approvedEntryNotice = s; e.Accept(); }
                else StopForDialog("已按你的选择取消学校确认，本次查询已停止。");
            });
        }

        private void StopForDialog(string reason) {
            Fail(reason);
            Idle();
        }
        private void ExplainAndStop(CoreWebView2ScriptDialogOpeningEventArgs e, bool canRead, string reason) {
            if (!canRead) { StopForDialog(reason); return; }
            ShowNotice(e, "学校页面提示", "以下是学校页面的原文。点“确定”仅关闭此说明并停止本次查询。", false,
                       delegate(bool ignored) { StopForDialog(reason); });
        }

        private void ShowNotice(CoreWebView2ScriptDialogOpeningEventArgs e, string title,
                                string caption, bool decision, Action<bool> answer) {
            if (dismissDialog != null) { StopForDialog("学校页面连续要求确认，本次查询已停止。"); return; }
            var deferral = e.GetDeferral();
            string key = token;
            ulong nav = navigation;
            NoticeWindow window = null;
            bool ended = false;
            Action<bool,bool> finish = delegate(bool submitted, bool yes) {
                if (ended) return;
                ended = true;
                dismissDialog = null;
                try {
                    if (submitted && key == token && nav == navigation && !quitting) answer(yes);
                } finally {
                    deferral.Complete();
                    if (window != null && !window.IsDisposed) window.Close();
                }
            };
            dismissDialog = delegate { finish(false, false); };
            // Run UI after the WebView2 callback has returned, without nesting
            // a modal message loop or blocking the native IPC command queue.
            BeginInvoke(new Action(delegate {
                if (ended) return;
                if (quitting || token != key || navigation != nav || !Visible) { finish(false, false); return; }
                window = new NoticeWindow(title, caption, e.Message ?? "", decision);
                window.Answered += delegate(bool yes) { finish(true, yes); };
                window.FormClosed += delegate { window = null; finish(true, false); };
                window.Show(this);
            }));
        }

        // Registered only for unattended navigation. Conditional discovery waits
        // for input. An actual WebAuthn challenge is handled by a visible retry.
        private const string PasskeyGuard = @"(()=>{
          if(location.protocol!=='https:' || !/(^|\.)ecnu\.edu\.cn$/.test(location.hostname))return;
          const p=window.CredentialsContainer && CredentialsContainer.prototype;
          if(!p)return;
          for(const k of ['get','create']){
            const original=p[k];
            if(typeof original!=='function')continue;
            Object.defineProperty(p,k,{configurable:true,writable:true,value:function(options){
              if(!options||!options.publicKey)return original.apply(this,arguments);
              if(options.mediation==='conditional')return new Promise(()=>{});
              window.__ecnuDormBlocked=true;
              const d=window.__ecnuDormDocument;
              if(d)chrome.webview.postMessage({document:d.id,blocked:true});
              return Promise.reject(new DOMException('Interactive sign-in required','NotAllowedError'));
            }});
          }
        })();";
    }
}
