# db-version v1.0 — версия конфигурации и расширений информационной базы 1С
# Source: https://github.com/Nikolay-Shirokov/cc-1c-skills
<#
.SYNOPSIS
    Показывает версии расширений в базе и актуальную версию конфигурации.

.DESCRIPTION
    Версии конфигурации в СУБД нет: файл version таблицы Config хранит идентификатор формата
    ({216,0,{80327,0}}), а не релиз. Поэтому config-version обновляет существующую выгрузку
    режимом Changes и читает <Version> из Configuration.xml до и после — расхождение и есть дрейф.
    Расширения и их версии читает ibcmd (infobase config extension list); в режиме extension
    у ibcmd нет --user, creds передаются только в этой форме.
#>
[CmdletBinding(PositionalBinding=$false)]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('ext-list', 'config-version')]
    [string]$Command,

    [string]$ConfigDir,

    [string]$InfoBasePath,
    [string]$InfoBaseServer,
    [string]$InfoBaseRef,
    [string]$UserName,
    [string]$Password,

    [string]$OutFile
)

$ErrorActionPreference = 'Stop'
trap { Write-Host "Error: $($_.Exception.Message) ($($_.InvocationInfo.ScriptName):$($_.InvocationInfo.ScriptLineNumber))" -ForegroundColor Red; exit 1 }
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$script:IbcmdNoUserTimeoutSec = 10
$script:IbcmdNoUserHint = '[ibcmd] Без -UserName/пароля ibcmd читает вход из консоли и может зависнуть.'
$script:IbcmdAborted = "[ibcmd] Прервано через $script:IbcmdNoUserTimeoutSec с — ibcmd ждал вход в ИБ."

$script:lines = @()
function Out([string]$text) { $script:lines += $text }

function Fail([string]$message) {
    Write-Host "[ERROR] $message"
    if ($OutFile) { Write-Output $script:lines }
    exit 1
}

# --- Реестр баз и запись базы -------------------------------------------------
function Find-V8Project([string]$startDir) {
    $d = $startDir
    for ($i = 0; $i -lt 20 -and $d; $i++) {
        $pj = Join-Path $d ".v8-project.json"
        if (Test-Path $pj) { return $pj }
        $parent = [System.IO.Path]::GetDirectoryName($d)
        if ($parent -eq $d) { break }
        $d = $parent
    }
    return $null
}

function Find-DatabaseRecord([string]$key) {
    $pf = Find-V8Project (Get-Location).Path
    if (-not $pf) { return $null }
    try { $proj = Get-Content $pf -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $null }
    $script:project = $proj
    if (-not $proj.databases) { return $null }
    if (-not $key) {
        foreach ($db in $proj.databases) { if ($db.default) { return $db } }
        return $null
    }
    foreach ($db in $proj.databases) {
        if ($db.id -and $db.id.Equals($key, [System.StringComparison]::OrdinalIgnoreCase)) { return $db }
        if ($db.name -and $db.name.Equals($key, [System.StringComparison]::OrdinalIgnoreCase)) { return $db }
        if ($db.ref -and $db.ref.Equals($key, [System.StringComparison]::OrdinalIgnoreCase)) { return $db }
        if ($db.aliases) {
            foreach ($a in $db.aliases) {
                if ($a -and $a.Equals($key, [System.StringComparison]::OrdinalIgnoreCase)) { return $db }
            }
        }
    }
    return $null
}

$script:project = $null
$rec = Find-DatabaseRecord $InfoBaseRef

$server = $InfoBaseServer
$ref = $null
$path = $InfoBasePath
if ($rec) {
    if (-not $server -and $rec.server) { $server = [string]$rec.server }
    if ($rec.ref) { $ref = [string]$rec.ref }
    if (-not $path -and $rec.path) { $path = [string]$rec.path }
} elseif ($InfoBaseRef -and -not $InfoBaseServer) {
    $server = 'localhost'
    $ref = $InfoBaseRef
} elseif ($InfoBaseRef) {
    $ref = $InfoBaseRef
}

if (-not $path -and -not ($server -and $ref)) {
    Fail 'Укажите базу: -InfoBaseRef <id|имя|алиас из .v8-project.json> либо -InfoBaseServer/-InfoBaseRef, либо -InfoBasePath.'
}

# --- Учётные данные ИБ: параметры, затем HKCU\Environment ---------------------
$envRec = Get-ItemProperty 'HKCU:\Environment' -ErrorAction SilentlyContinue
$user = $UserName
if (-not $user -and $envRec) { $user = [string]$envRec.V8_DB_USER }
$pwd = $Password
if (-not $pwd -and $envRec) { $pwd = [string]$envRec.V8_DB_PASS }

# --- Платформа и ibcmd --------------------------------------------------------
$v8path = $null
if ($rec -and $rec.v8path) { $v8path = [string]$rec.v8path }
if (-not $v8path -and $script:project -and $script:project.v8path) { $v8path = [string]$script:project.v8path }

function Get-IbcmdPath([string]$v8path) {
    if (-not $v8path) { return $null }
    if ($v8path -match '\\bin\\?$') { return (Join-Path $v8path 'ibcmd.exe') }
    $dir = [System.IO.Path]::GetDirectoryName($v8path)
    if ($dir -and $dir -match '\\bin\\?$') { return (Join-Path $dir.TrimEnd('\') 'ibcmd.exe') }
    return (Join-Path $v8path 'bin\ibcmd.exe')
}

# Реквизиты СУБД для ibcmd: из dbms-блока записи, пароль — из него же или SQL_DB_PASS.
function Get-IbcmdDbArgs {
    $usr = $null; $pass = $null
    if ($rec -and $rec.dbms -and [string]$rec.dbms.kind -eq 'MSSQLServer') {
        $usr = [string]$rec.dbms.user
        $pass = [string]$rec.dbms.password
    }
    $sUsr = [Environment]::GetEnvironmentVariable('SQL_DB_USER', 'User')
    $sPass = [Environment]::GetEnvironmentVariable('SQL_DB_PASS', 'User')
    if (-not $pass -and $sPass) { $pass = $sPass; if (-not $usr) { $usr = $sUsr } }
    if (-not $pass -and -not $path) { return $null }
    if (-not $rec -or -not $rec.dbms) { return $null }
    $args = @()
    if (-not $path) {
        if ($pass -and $usr) { $args += "--db-user=$usr"; $args += "--db-pwd=$pass" }
    }
    return $args
}

# --- Ограниченный запуск платформы -------------------------------------------
function ConvertFrom-PlatformBytes {
    # ibcmd writes UTF-8 (checked on 8.3.24, 8.3.27, 8.5), a crashing 1cv8 may still emit
    # OEM text. Decode strictly as UTF-8 and fall back to cp866 on invalid bytes — guessing
    # one of them outright mangles Cyrillic.
    param([byte[]]$Bytes)
    if (-not $Bytes -or $Bytes.Length -eq 0) { return '' }
    try {
        $strict = New-Object System.Text.UTF8Encoding($false, $true)
        return $strict.GetString($Bytes)
    } catch {
        return [System.Text.Encoding]::GetEncoding(866).GetString($Bytes)
    }
}

function Initialize-PlatformProcess {
    # Process.Start hands the child EVERY inheritable handle we hold, not only the pipes made
    # for it, and PowerShell keeps copies of its own stdout among them. A process the platform
    # leaves behind (crashpad_handler on 8.5) would then hold our caller's pipe open long after
    # we exit, and the caller hangs. PlatformProcess starts the platform the way Python does:
    # with an explicit list of the three handles it may inherit. Compiled once per run; if the
    # compiler is unavailable, $false sends the caller back to Process.Start.
    if ($null -ne $script:platformProcessReady) { return $script:platformProcessReady }
    $script:platformProcessReady = $false
    try {
        Add-Type -ErrorAction Stop -TypeDefinition @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

public static class PlatformProcess {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO {
        public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct STARTUPINFOEX { public STARTUPINFO StartupInfo; public IntPtr lpAttributeList; }
    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }
    [StructLayout(LayoutKind.Sequential)]
    struct SECURITY_ATTRIBUTES { public int nLength; public IntPtr lpSecurityDescriptor; public bool bInheritHandle; }

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CreatePipe(out IntPtr read, out IntPtr write, ref SECURITY_ATTRIBUTES sa, int size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetHandleInformation(IntPtr h, int mask, int flags);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool UpdateProcThreadAttribute(IntPtr list, int flags, IntPtr attr, IntPtr value, IntPtr size, IntPtr prev, IntPtr retSize);
    [DllImport("kernel32.dll")]
    static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcess(string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit, int flags, IntPtr env, string cwd, ref STARTUPINFOEX si, out PROCESS_INFORMATION pi);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern int WaitForSingleObject(IntPtr h, int ms);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetExitCodeProcess(IntPtr h, out int code);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool TerminateProcess(IntPtr h, uint code);

    const int HANDLE_FLAG_INHERIT = 1;
    const int STARTF_USESTDHANDLES = 0x100;
    const int EXTENDED_STARTUPINFO_PRESENT = 0x80000;
    const int CREATE_NO_WINDOW = 0x8000000;
    static readonly IntPtr PROC_THREAD_ATTRIBUTE_HANDLE_LIST = (IntPtr)0x20002;

    // Runs "exe" arguments with stdin at EOF and both output pipes captured. Waits for the
    // process itself (timeoutMs, -1 = forever), then gives the readers drainMs to collect what
    // is already buffered. A run cut by the timeout is terminated and reports -1.
    public static int Run(string exe, string arguments, int drainMs, int timeoutMs, out byte[] stdout, out byte[] stderr, out bool timedOut) {
        timedOut = false;
        var sa = new SECURITY_ATTRIBUTES();
        sa.nLength = Marshal.SizeOf(sa);
        sa.bInheritHandle = true;
        IntPtr inR = IntPtr.Zero, inW = IntPtr.Zero, outR = IntPtr.Zero, outW = IntPtr.Zero, errR = IntPtr.Zero, errW = IntPtr.Zero;
        IntPtr attrs = IntPtr.Zero, handles = IntPtr.Zero;
        bool attrsReady = false, started = false;
        var pi = new PROCESS_INFORMATION();
        try {
            if (!CreatePipe(out inR, out inW, ref sa, 0) || !CreatePipe(out outR, out outW, ref sa, 0)
                || !CreatePipe(out errR, out errW, ref sa, 0)) throw new Win32Exception();
            // Our ends of the pipes stay with us
            SetHandleInformation(inW, HANDLE_FLAG_INHERIT, 0);
            SetHandleInformation(outR, HANDLE_FLAG_INHERIT, 0);
            SetHandleInformation(errR, HANDLE_FLAG_INHERIT, 0);

            var size = IntPtr.Zero;
            InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
            attrs = Marshal.AllocHGlobal(size);
            if (!InitializeProcThreadAttributeList(attrs, 1, 0, ref size)) throw new Win32Exception();
            attrsReady = true;
            handles = Marshal.AllocHGlobal(3 * IntPtr.Size);
            Marshal.WriteIntPtr(handles, 0, inR);
            Marshal.WriteIntPtr(handles, IntPtr.Size, outW);
            Marshal.WriteIntPtr(handles, 2 * IntPtr.Size, errW);
            if (!UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles,
                (IntPtr)(3 * IntPtr.Size), IntPtr.Zero, IntPtr.Zero)) throw new Win32Exception();

            var si = new STARTUPINFOEX();
            si.StartupInfo.cb = Marshal.SizeOf(si);
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            si.StartupInfo.hStdInput = inR;
            si.StartupInfo.hStdOutput = outW;
            si.StartupInfo.hStdError = errW;
            si.lpAttributeList = attrs;
            // Same command line as Process.Start builds: quoted program (left as is if already
            // quoted), then the arguments
            var program = exe.Length > 1 && exe[0] == '"' && exe[exe.Length - 1] == '"' ? exe : "\"" + exe + "\"";
            var cmd = new StringBuilder(program + (string.IsNullOrEmpty(arguments) ? "" : " " + arguments));
            if (!CreateProcess(null, cmd, IntPtr.Zero, IntPtr.Zero, true,
                EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, IntPtr.Zero, null, ref si, out pi)) {
                // System messages for a bad executable carry a %1 placeholder for its name
                var e = new Win32Exception();
                throw new Win32Exception(e.NativeErrorCode, e.Message.Replace("%1", exe));
            }
            started = true;
        } finally {
            // The child's ends are its own now; closing stdin's write end gives it EOF
            foreach (var h in new[] { inR, outW, errW, inW }) if (h != IntPtr.Zero) CloseHandle(h);
            if (!started) {
                if (outR != IntPtr.Zero) CloseHandle(outR);
                if (errR != IntPtr.Zero) CloseHandle(errR);
            }
            if (attrsReady) DeleteProcThreadAttributeList(attrs);
            if (attrs != IntPtr.Zero) Marshal.FreeHGlobal(attrs);
            if (handles != IntPtr.Zero) Marshal.FreeHGlobal(handles);
        }
        CloseHandle(pi.hThread);

        var outBuf = new MemoryStream();
        var errBuf = new MemoryStream();
        var readers = new[] { Drain(outR, outBuf), Drain(errR, errBuf) };
        int code;
        try {
            // WAIT_TIMEOUT = 0x102; a bounded run that expires printed the login prompt over and
            // over, so it is killed and its megabytes of noise are dropped by the caller.
            if (WaitForSingleObject(pi.hProcess, timeoutMs) == 0x102) {
                timedOut = true;
                TerminateProcess(pi.hProcess, 1);
                WaitForSingleObject(pi.hProcess, 5000);
                code = -1;
            } else if (!GetExitCodeProcess(pi.hProcess, out code)) {
                throw new Win32Exception();
            }
        } finally {
            CloseHandle(pi.hProcess);
        }
        var deadline = DateTime.UtcNow.AddMilliseconds(drainMs);
        foreach (var t in readers) t.Join(Math.Max(0, (int)(deadline - DateTime.UtcNow).TotalMilliseconds));
        lock (outBuf) stdout = outBuf.ToArray();
        lock (errBuf) stderr = errBuf.ToArray();
        return code;
    }

    // Reads in chunks: a held pipe never reaches EOF, so whatever arrived must already be in buf
    static Thread Drain(IntPtr handle, MemoryStream buf) {
        var t = new Thread(() => {
            try {
                using (var fs = new FileStream(new SafeFileHandle(handle, true), FileAccess.Read, 4096, false)) {
                    var chunk = new byte[65536];
                    int n;
                    while ((n = fs.Read(chunk, 0, chunk.Length)) > 0) lock (buf) buf.Write(chunk, 0, n);
                }
            } catch (Exception) { }   // anything escaping a background thread kills powershell
        });
        t.IsBackground = true;
        t.Start();
        return t;
    }
}
'@
        $script:platformProcessReady = $true
    } catch { }
    return $script:platformProcessReady
}

function Invoke-PlatformProcess {
    # Run the platform non-interactively and capture its console output. Capturing keeps the
    # child's text out of our stream until we print it labelled (and out of the wrong encoding).
    # Returns @{ Output; ExitCode; TimedOut }. A -TimeoutSec run that expires is killed and
    # reported with ExitCode -1; what it printed is dropped as noise.
    #
    # Quoting differs by engine, so the caller says which it built:
    #   ibcmd    — tokens are bare (--db-path=C:\a b), the whole token gets quoted here;
    #   1cv8     — -PreQuoted: the caller already put quotes inside the token (File="C:\a b"),
    #              which is where 1C's own parser expects them; quoting again breaks the value.
    param([string]$Exe, [string[]]$ProcArgs, [switch]$PreQuoted, [int]$TimeoutSec = 0)
    $arguments = if ($PreQuoted) {
        $ProcArgs -join ' '
    } else {
        ($ProcArgs | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
    }
    $timedOut = $false
    # Wait for the process, not for EOF: a child it leaves behind (crashpad_handler on 8.5)
    # inherits the pipes and keeps them open. By the time the platform exits, what it wrote
    # is already buffered and drains at once; the 1 s only covers a held pipe.
    if (Initialize-PlatformProcess) {
        $outBytes = $null
        $errBytes = $null
        $timeoutMs = if ($TimeoutSec -gt 0) { $TimeoutSec * 1000 } else { -1 }
        $code = [PlatformProcess]::Run($Exe, $arguments, 1000, $timeoutMs, [ref]$outBytes, [ref]$errBytes, [ref]$timedOut)
    } else {
        # No compiler: Process.Start leaks our handles to the platform, but we still never
        # hang on a held pipe ourselves.
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $Exe
        $psi.Arguments = $arguments
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $p.StandardInput.Close()
        # Both streams are drained in parallel: reading them one after another deadlocks
        # as soon as the other one fills its pipe buffer.
        $errMs = New-Object System.IO.MemoryStream
        $errTask = $p.StandardError.BaseStream.CopyToAsync($errMs)
        $outMs = New-Object System.IO.MemoryStream
        $outTask = $p.StandardOutput.BaseStream.CopyToAsync($outMs)
        $drain = @($outTask, $errTask)
        if ($TimeoutSec -gt 0) {
            if (-not $p.WaitForExit($TimeoutSec * 1000)) {
                $timedOut = $true
                # Killing the whole tree exists only on .NET Core; Windows PowerShell has the child.
                try { $p.Kill($true) } catch { try { $p.Kill() } catch { } }
                [void]$p.WaitForExit(5000)
            }
        } else {
            $p.WaitForExit()
        }
        [void][System.Threading.Tasks.Task]::WaitAll($drain, 1000)
        $outBytes = $outMs.ToArray()
        $errBytes = $errMs.ToArray()
        $code = if ($timedOut -or -not $p.HasExited) { -1 } else { $p.ExitCode }
    }
    $out = ConvertFrom-PlatformBytes $outBytes
    $err = ConvertFrom-PlatformBytes $errBytes
    if ($err) { $out += $err }
    # A bounded run that expired printed the login prompt over and over — that is noise,
    # and megabytes of it would bury the abort message.
    if ($timedOut) { $out = '' }
    return [pscustomobject]@{ Output = $out; ExitCode = $code; TimedOut = $timedOut }
}

# --- Команда ext-list ---------------------------------------------------------
function Invoke-ExtList {
    $ibcmd = Get-IbcmdPath $v8path
    if (-not $ibcmd -or -not (Test-Path $ibcmd)) {
        Fail "ibcmd не найден рядом с платформой ($v8path) — расширения читает только он."
    }
    if (-not $user) { Fail 'Нет -UserName (и пусто V8_DB_USER): ibcmd без учётки ИБ виснет на приглашении входа.' }

    # Мёртвый процесс в lock.pid блокирует следующие запуски ibcmd — файл снимаем.
    $lockFile = Join-Path $env:LOCALAPPDATA '1C\1cv8\standalone-server\lock.pid'
    if (Test-Path $lockFile) {
        $lockPid = (Get-Content $lockFile -Raw -ErrorAction SilentlyContinue).Trim()
        if ($lockPid -match '^\d+$' -and -not (Get-Process -Id ([int]$lockPid) -ErrorAction SilentlyContinue)) {
            Remove-Item $lockFile -Force -ErrorAction SilentlyContinue
        }
    }

    $opArgs = @('infobase', 'config', 'extension', 'list')
    $dbArgs = Get-IbcmdDbArgs
    $conn = @()
    if ($path) {
        $conn += "--db-path=$path"
        if ($dbArgs) { $conn += $dbArgs }
    } else {
        if (-not $dbArgs) {
            Fail 'Серверная база: ibcmd подключается через СУБД — нужен блок dbms в записи базы (kind/server/name) и SQL_DB_PASS, либо -InfoBasePath.'
        }
        $conn += '--dbms=MSSQLServer'
        $conn += "--db-server=$server"
        $conn += "--db-name=$ref"
        $conn += $dbArgs
    }
    $conn += "--user=$user"
    if ($pwd) { $conn += "--password=$pwd" }

    $displayArgs = @($opArgs) + @($conn | ForEach-Object { if ($_ -match '^--password=|^--db-pwd=') { ($_ -split '=')[0] + '=***' } else { $_ } })
    Write-Host "Running: ibcmd $($displayArgs -join ' ')"
    if (-not $user) { Write-Host $script:IbcmdNoUserHint -ForegroundColor Yellow }
    $ibTimeout = 120
    $res = Invoke-PlatformProcess $ibcmd ($opArgs + $conn) -TimeoutSec $ibTimeout
    if ($res.TimedOut) { Write-Host $script:IbcmdAborted -ForegroundColor Red; Fail 'ibcmd не ответил за отведённое время.' }
    if ($res.ExitCode -ne 0) { Fail "ibcmd завершился с кодом $($res.ExitCode): $($res.Output)" }

    $rows = ($res.Output -split "`r?`n") | Where-Object { $_ -match '^\s*(name|version)\s*:' }
    if (-not $rows) { Fail "ibcmd не вернул список расширений. Вывод: $($res.Output)" }
    foreach ($r in $rows) { Out $r.TrimEnd() }
}

# --- Команда config-version ---------------------------------------------------
function Invoke-ConfigVersion {
    if (-not $ConfigDir) { Fail 'Укажите -ConfigDir: каталог существующей выгрузки с ConfigDumpInfo.xml (обновление идёт режимом Changes).' }
    $cfgXml = Join-Path $ConfigDir 'Configuration.xml'
    if (-not (Test-Path $cfgXml)) { Fail "В $ConfigDir нет Configuration.xml — сперва полная выгрузка (/db-dump-xml -Mode Full)." }
    if (-not (Test-Path (Join-Path $ConfigDir 'ConfigDumpInfo.xml'))) {
        Fail "В $ConfigDir нет ConfigDumpInfo.xml — режим Changes невозможен; нужна полная выгрузка (/db-dump-xml -Mode Full)."
    }

    function Read-Version([string]$file) {
        $m = Select-String -LiteralPath $file -Pattern '<Version>([^<]*)</Version>' -ErrorAction SilentlyContinue
        if ($m -and $m.Matches.Count -gt 0) { return $m.Matches[0].Groups[1].Value }
        return $null
    }

    $before = Read-Version $cfgXml
    Out "CONFIG_VERSION_BEFORE=$before"

    $skillsRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $dumper = Join-Path $skillsRoot 'db-dump-xml\scripts\db-dump-xml.ps1'
    if (-not (Test-Path $dumper)) { Fail "Не найден скрипт выгрузки: $dumper" }

    $params = @{ ConfigDir = $ConfigDir; Mode = 'Changes' }
    if ($path) { $params.InfoBasePath = $path } else { $params.InfoBaseServer = $server; $params.InfoBaseRef = $ref }
    if ($user) { $params.UserName = $user }
    if ($pwd) { $params.Password = $pwd }

    $log = [System.IO.Path]::GetTempFileName()
    try {
        & $dumper @params *> $log
        $code = $LASTEXITCODE
    } finally {
        $logText = Get-Content $log -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
        Remove-Item $log -Force -ErrorAction SilentlyContinue
    }
    if ($code -ne 0) {
        $tail = ($logText -split "`r?`n" | Select-Object -Last 6) -join ' / '
        Fail "Выгрузка не удалась (код $code): $tail"
    }

    $after = Read-Version $cfgXml
    Out "CONFIG_VERSION_AFTER=$after"
    if ($before -and $after -and $before -ne $after) {
        Out 'DRIFT=yes'
    } elseif ($before -and $after) {
        Out 'DRIFT=no'
    } else {
        Out 'DRIFT=unknown'
    }
}

# --- Диспетчер и вывод --------------------------------------------------------
switch ($Command) {
    'ext-list'       { Invoke-ExtList }
    'config-version' { Invoke-ConfigVersion }
}

if ($OutFile) {
    $script:lines | Set-Content -Encoding UTF8 -LiteralPath $OutFile
    Write-Host "OK: $OutFile"
} else {
    $script:lines | ForEach-Object { Write-Output $_ }
}
