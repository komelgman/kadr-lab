"""Exercise Inno's prerequisite code with simulated registry, DLLs and child process.

Only the throwaway test script substitutes Win32 calls. No elevation, registry
writes, real redist execution or network access is needed.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

# This script calls EnsureVCRuntime in the same PrepareToInstall event as the wizard.
PRELUDE = r"""
[Setup]
AppName=VC test
AppVersion=1
DefaultDirName={tmp}\dummy
SetupArchitecture=x64
PrivilegesRequired=lowest
Uninstallable=no
CreateAppDir=no
OutputBaseFilename=fixture
OutputDir=.
[Code]
var
  Scenario: String;
  Ran: Boolean;

function MockRegistered(Root: Integer; Key, Name: String; var Installed: Cardinal): Boolean;
begin
  Installed := 1;
  Result := Ran or (Scenario = 'old') or (Scenario = 'missing-dll') or
    ((Scenario = 'ready') and (Root = HKLM64)) or ((Scenario = 'newer') and (Root = HKLM32));
  if Scenario = 'postcheck' then Result := False;
end;

function MockVersion(Name: String; var MS, LS: Cardinal): Boolean;
begin
  MS := (14 shl 16) + 51;
  LS := 36247 shl 16;
  if Scenario = 'newer' then MS := MS + 1;
  if (Scenario = 'old') and not Ran then LS := 36246 shl 16;
  Result := Ran or (Scenario <> 'missing-dll') or (Pos('vcruntime140_1.dll', Name) = 0);
end;

function MockDownload(Url, Name, Expected: String; Progress: TOnDownloadProgress): Int64;
begin
  if (Scenario = 'offline') or (Length(Expected) <> 64) then RaiseException('Download failed');
  Log('Fixture: download');
  Result := 10;
end;

function MockHash(Name: String): String;
begin
  if Scenario = 'corrupt' then Result := 'wrong' else Result := 'PIN_VALUE';
end;

function MockExec(FileName, Params, WorkingDir: String; Show: Integer; Wait: TExecWait; var Status: Integer): Boolean;
begin
  if (FileName <> ExpandConstant('{tmp}\VC_redist.x64.exe')) or
     (Params <> '/install /quiet /norestart') or (Wait <> ewWaitUntilTerminated) then
    RaiseException('Unexpected command');
  Log('Fixture: exec');
  Ran := True;
  Result := Scenario <> 'spawn';
  Status := 0;
  if Scenario = 'spawn' then Status := 5;
  if Scenario = 'cancel' then Status := -2147023673;
  if Scenario = 'restart' then Status := 3010;
  if Scenario = 'race' then Status := 1638;
  if Scenario = 'failure' then Status := 1603;
end;
"""
EVENT = r"""
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Scenario := ExpandConstant('{param:CASE|missing}');
  Result := EnsureVCRuntime;
  if NeedsRestart then Log('Fixture: restart');
end;
"""


@unittest.skipUnless(os.name == 'nt' and os.getenv('KADR_ISCC'), 'Set KADR_ISCC to ISCC.exe')
class VCRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        code = Path(__file__).with_name('VCRuntime.iss').read_text('utf-8-sig')
        for native, mock in [('RegQueryDWordValue', 'MockRegistered'), ('GetVersionNumbers', 'MockVersion'),
                             ('Exec', 'MockExec'), ('DownloadTemporaryFile', 'MockDownload'),
                             ('GetSHA256OfFile', 'MockHash')]:
            if code.count(native + '(') != 1:
                raise AssertionError('Unexpected call sites for ' + native)
            code = code.replace(native + '(', mock + '(')
        pin = code.split("VCHash = '")[1].split("'")[0]
        script = cls.root / 'fixture.iss'
        script.write_text(PRELUDE.replace('PIN_VALUE', pin) + code + EVENT, encoding='utf-8-sig')
        subprocess.run([os.environ['KADR_ISCC'], '/Q', script], check=True, cwd=cls.root)

    def test_prerequisite(self):
        for case in ('ready', 'newer', 'missing', 'old', 'missing-dll', 'race', 'failure',
                     'postcheck', 'cancel', 'restart', 'spawn', 'offline', 'corrupt', 'local'):
            with self.subTest(case=case):
                local = case in ('corrupt', 'local')
                if local:
                    (self.root / 'VC_redist.x64.exe').write_bytes(b'fixture')
                log = self.root / (case + '.log')
                result = subprocess.run([self.root / 'fixture.exe', '/VERYSILENT', '/NORESTART',
                                         '/SUPPRESSMSGBOXES', '/SP-', '/CASE=' + case, '/LOG=' + str(log)],
                                        cwd=self.root, timeout=30)
                text = log.read_text('utf-8-sig', errors='replace')
                self.assertEqual(result.returncode == 0,
                    case in ('ready', 'newer', 'missing', 'old', 'missing-dll', 'race', 'local'), text[-850:])
                self.assertEqual('Fixture: exec' in text, case not in ('ready', 'newer', 'offline', 'corrupt'))
                self.assertNotIn('Fixture: restart', text, 'Inno must never reboot the machine for VC++')
                self.assertEqual('Перезагрузите Windows' in text, case == 'restart')
                self.assertEqual('Kadr VC++ x64: local package' in text, local)
                self.assertEqual('Kadr VC++ x64: download' in text, not local and case not in ('ready', 'newer'))


if __name__ == '__main__':
    unittest.main()
