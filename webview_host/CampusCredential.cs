using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// Paired with dorm_electricity/credentials.py. No password travels over IPC.
internal static class CampusCredential {
    private const string Prefix = "ECNUDormElectricity/WebView2/";
    private const uint Generic = 1, LocalMachine = 2;
    private const int MaxBlob = 5 * 512;

    [StructLayout(LayoutKind.Sequential)]
    private struct Credential {
        public uint Flags, Type;
        public IntPtr TargetName, Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public int BlobSize;
        public IntPtr Blob;
        public uint Persist, AttributeCount;
        public IntPtr Attributes, TargetAlias, UserName;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern bool CredReadW(string target, uint type, uint flags, out IntPtr credential);

    [DllImport("advapi32.dll", ExactSpelling = true)]
    private static extern void CredFree(IntPtr credential);

    internal static bool TryRead(string profile, out string student, out string password) {
        student = password = null;
        IntPtr pointer = IntPtr.Zero;
        Credential entry = new Credential();
        try {
            string id = Path.GetFileName(profile);
            if (String.IsNullOrEmpty(id) || !Regex.IsMatch(id, @"\A[0-9a-f]{64}\z")) return false;
            IntPtr result;
            if (!CredReadW(Prefix + id, Generic, 0, out result)) return false;
            pointer = result;
            entry = (Credential)Marshal.PtrToStructure(pointer, typeof(Credential));
            if (entry.Persist != LocalMachine || entry.Type != Generic || entry.Blob == IntPtr.Zero ||
                entry.BlobSize <= 0 || entry.BlobSize > MaxBlob || entry.BlobSize % 2 != 0) return false;
            string user = Marshal.PtrToStringUni(entry.UserName);
            if (String.IsNullOrEmpty(user)) return false;
            using (var sha = SHA256.Create()) {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(user));
                if (!String.Equals(BitConverter.ToString(hash).Replace("-", ""), id,
                                   StringComparison.OrdinalIgnoreCase)) return false;
            }
            string secret = Marshal.PtrToStringUni(entry.Blob, entry.BlobSize / 2);
            if (secret.IndexOfAny(new[] { '\0', '\r', '\n' }) >= 0) return false;
            student = user;
            password = secret;
            return true;
        } catch (Exception) {
            return false;
        } finally {
            if (pointer != IntPtr.Zero) {
                if (entry.Blob != IntPtr.Zero && entry.BlobSize > 0 && entry.BlobSize <= MaxBlob)
                    Marshal.Copy(new byte[entry.BlobSize], 0, entry.Blob, entry.BlobSize);
                CredFree(pointer);
            }
        }
    }
}
