// Start the adjacent, isolated interpreter without depending on PATH or a shell.
#define UNICODE
#include <windows.h>
#include <wchar.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR args, int show) {
    WCHAR path[32768];
    const WCHAR suffix[] = L"runtime\\pythonw.exe";
    DWORD length = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (length && length < ARRAYSIZE(path) - ARRAYSIZE(suffix)) {
        WCHAR *slash = wcsrchr(path, L'\\');
        if (slash) {
            wcscpy(slash + 1, suffix);
            STARTUPINFOW startup = { .cb = sizeof(startup) };
            PROCESS_INFORMATION process;
            WCHAR command[] = L"pythonw.exe -I -B -m freefall.desktop";
            if (CreateProcessW(path, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) {
                CloseHandle(process.hThread);
                WaitForSingleObject(process.hProcess, INFINITE);
                DWORD status = 1;
                GetExitCodeProcess(process.hProcess, &status);
                CloseHandle(process.hProcess);
                if (status == 0) return 0;
            }
        }
    }
    MessageBoxW(NULL, L"Voice-control-agent could not start. Extract the entire ZIP, then try again. "
                      L"For diagnostics run runtime\\python.exe -I -m freefall.desktop in a terminal.",
                L"Voice-control-agent", MB_OK | MB_ICONERROR);
    return 1;
}
