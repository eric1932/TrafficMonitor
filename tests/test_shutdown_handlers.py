"""Compile TrafficMonitor's actual handler bodies with fake MFC and save calls.

Run in an MSVC developer shell with Python 3. The two baselines are read
from Git. The candidate is read from the worktree. No windows are created,
and neither Windows nor any running app receives a message.
"""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
V186 = "02a817a069bac6bf4d263b5209d9c1b07fe2f950"
BASE = "930f17533d6098989ebad62f210aa97d75ef174b"
SRC = "TrafficMonitor/TrafficMonitorDlg.cpp"
HEADER = "TrafficMonitor/TrafficMonitorDlg.h"

STUBS = r'''
extern "C" int puts(const char *);
using BOOL = int;
constexpr int TRUE = 1, FALSE = 0;
#define _T(x) L##x
#define CHECK(test) do { if (!(test)) { puts("FAILED: " #test); return 1; } } while (0)

unsigned flags;
int queries;
bool failSave;
char calls[128];
int pos;
void mark(char c) { if (pos < 127) calls[pos++] = c; calls[pos] = 0; }
bool trace(const char *s) {
    int i = 0;
    while (s[i] && s[i] == calls[i]) ++i;
    return s[i] == calls[i];
}
struct Path {
    Path operator+(const wchar_t *) const { return {}; }
    const wchar_t *c_str() const { return L""; }
};
struct App {
    bool m_cannot_save_config_warning = true;
    bool m_cannot_save_global_config_warning = true;
    bool m_debug_log = false;
    Path m_config_dir;
    void SaveConfig() {
        mark('C');
        if (failSave && m_cannot_save_config_warning) mark('!');
    }
    void SaveGlobalConfig() { mark('G'); }
} theApp;
struct CCommon {
    static void WriteLog(const wchar_t *, const wchar_t *) { mark('D'); }
};
struct CDialog {
    // Main dialog, no Restart Manager support. Models the observed MFC branch.
    BOOL OnQueryEndSession() { ++queries; return (flags & 1u) ? FALSE : TRUE; }
    void OnEndSession(BOOL ending) { mark(ending ? 'E' : 'X'); }
};
struct CTrafficMonitorDlg : CDialog {
    BOOL OnQueryEndSession();
#if CANDIDATE
    void OnEndSession(BOOL);
#endif
    void SaveHistoryTraffic() { mark('H'); }
    void SaveHistoryTrafficFull() { mark('F'); }
    void BackupHistoryTrafficFile() { mark('B'); }
};
void reset(unsigned f) {
    theApp = App{};
    flags = f; queries = 0; pos = 0; calls[0] = 0; failSave = false;
}
'''

TESTS = r'''
int main() {
    CTrafficMonitorDlg app;
    // Ordinary, close-app, logoff, logoff + close-app, critical, combined.
    const unsigned variations[] = {0, 1, 0x80000000u, 0x80000001u, 0x40000000u, 0xc0000001u};
    for (unsigned f : variations) {
        reset(f);
#if CANDIDATE
        CHECK(app.OnQueryEndSession() == TRUE);
        CHECK(app.OnQueryEndSession() == TRUE);
        CHECK(queries == 0 && trace(""));
        app.OnEndSession(FALSE);
        CHECK(trace("X"));
        CHECK(theApp.m_cannot_save_config_warning && theApp.m_cannot_save_global_config_warning);
        CHECK(app.OnQueryEndSession() == TRUE);
        CHECK(trace("X"));
        app.OnEndSession(TRUE);
        CHECK(trace("XCGFBE"));
        reset(f);
        theApp.m_debug_log = true;
        failSave = true;
        CHECK(app.OnQueryEndSession() == TRUE);
        CHECK(trace(""));
        app.OnEndSession(TRUE);
        CHECK(trace("CGFBDE"));
        CHECK(!theApp.m_cannot_save_config_warning);
#else
        CHECK(app.OnQueryEndSession() == ((f & 1u) ? FALSE : TRUE));
        CHECK(queries == 1);
        if (f & 1u) { CHECK(trace("")); }
        else { CHECK(trace(OLDTRACE)); }
#endif
    }
    return 0;
}
'''


def extract(source, name):
    match = re.search(r"^(?:BOOL|void) CTrafficMonitorDlg::" + name +
                      r"\([^\n]*\)\n\{.*?^\}", source, re.M | re.S)
    if match is None:
        raise RuntimeError("Handler missing: " + name)
    return match.group(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", type=Path, help="Optional Zig executable for a local run without MSVC")
    args = parser.parse_args()
    repo = ROOT
    with tempfile.TemporaryDirectory() as directory:
        test_dir = Path(directory)
        for label, revision, old in (("V1.86", V186, "CGHB"),
                                     ("master", BASE, "CGFB"), ("patch", None, "")):
            if revision:
                source = subprocess.check_output(["git", "-C", str(repo), "show", revision + ":" + SRC],
                                                 encoding="utf-8-sig")
            else:
                source = (repo / SRC).read_text(encoding="utf-8-sig")
                header = (repo / HEADER).read_text(encoding="utf-8-sig")
                for directive in ("ON_WM_QUERYENDSESSION()", "ON_WM_ENDSESSION()"):
                    if source.count(directive) != 1:
                        raise RuntimeError("Check message map: " + directive)
                if "afx_msg void OnEndSession(BOOL bEnding);" not in header:
                    raise RuntimeError("Check OnEndSession declaration")
            code = extract(source, "OnQueryEndSession")
            if not revision:
                code += "\n" + extract(source, "OnEndSession")
            test = test_dir / "check.cpp"
            exe = test_dir / (label + ".exe")
            defines = f'#define CANDIDATE {int(not revision)}\n#define OLDTRACE "{old}"\n'
            test.write_text(defines + STUBS + code + TESTS, encoding="utf-8")
            if args.zig:
                build = [str(args.zig.resolve()), "c++", "-std=c++17", "-nostdinc++",
                         "-nostdlib++", test.name, "-o", exe.name]
            else:
                build = ["cl", "/nologo", "/utf-8", "/std:c++17", "/EHsc",
                         test.name, "/Fe:" + exe.name]
            subprocess.run(build, cwd=test_dir, check=True)
            subprocess.run([str(exe)], cwd=test_dir, check=True)
            print(label, "PASS", "baseline behavior reproduced" if revision else
                  "query, cancellation, confirmed end, simulated save failure, debug log, ordering",
                  "(6 flag combinations)", flush=True)


if __name__ == "__main__":
    main()
