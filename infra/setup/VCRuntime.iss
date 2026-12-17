{ Checked at install time when the audio translation engine is selected. }
const
  VCPackage = 'VC_redist.x64.exe';
  VCHash = '7aca0477c32519e54d888102ecf02495c8c05f83d61858a73bf75958ddc29835';
  VCUrl = 'https://download.visualstudio.microsoft.com/download/pr/c5d455ba-0384-409f-a5c4-c8faba4b0205/' +
          '7ACA0477C32519E54D888102ECF02495C8C05F83D61858A73BF75958DDC29835/VC_redist.x64.exe';
  VCKey = 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64';

function VCRegistered(Root: Integer): Boolean;
var Installed: Cardinal;
begin
  Result := RegQueryDWordValue(Root, VCKey, 'Installed', Installed) and (Installed = 1);
end;

function VCDllReady(Name: String): Boolean;
var MS, LS: Cardinal;
begin
  { Minimum tested runtime for the audio translation engine is 14.51.36247.0. }
  Result := GetVersionNumbers(ExpandConstant('{sys}\') + Name, MS, LS) and
    (ComparePackedVersion(PackVersionComponents(MS shr 16, MS and $FFFF, LS shr 16, LS and $FFFF),
                          PackVersionComponents(14, 51, 36247, 0)) >= 0);
end;

function VCRuntimeReady: Boolean;
begin
  Result := (VCRegistered(HKLM64) or VCRegistered(HKLM32)) and
    VCDllReady('msvcp140.dll') and VCDllReady('vcruntime140.dll') and VCDllReady('vcruntime140_1.dll');
end;

function VCSource: String;
begin
  Result := ExpandConstant('{src}\') + VCPackage;
end;

function VCNotice: String;
begin
  if VCRuntimeReady then Result := 'Visual C++ x64    ·    установлен'
  else if FileExists(VCSource) then
    Result := 'Visual C++ x64    ·    установка из папки выпуска. Потребуются права администратора.'
  else Result := 'Visual C++ x64    ·    загрузка с сайта Microsoft (19 МБ). Потребуются права администратора.';
end;

function EnsureVCRuntime: String;
var Installer: String; Status: Integer;
begin
  Result := '';
  if VCRuntimeReady then begin
    Log('Kadr VC++ x64: ready');
    exit;
  end;
  Installer := ExpandConstant('{tmp}\') + VCPackage;
  try
    if FileExists(VCSource) then begin
      Log('Kadr VC++ x64: local package');
      if not CopyFile(VCSource, Installer, False) then
        RaiseException('Не удалось скопировать ' + VCPackage + '.');
    end else begin
      Log('Kadr VC++ x64: download from Microsoft');
      DownloadTemporaryFile(VCUrl, VCPackage, VCHash, nil);
    end;
    if CompareText(GetSHA256OfFile(Installer), VCHash) <> 0 then
      RaiseException('Контрольная сумма SHA-256 не совпадает. Замените ' + VCPackage + '.');
  except
    Result := 'Не удалось подготовить Visual C++ x64. ' + GetExceptionMessage;
    Log(Result);
    exit;
  end;
  { The signed Microsoft bootstrapper requests elevation for its own installation. }
  Log('Kadr VC++ x64: install');
  if not Exec(Installer, '/install /quiet /norestart', ExpandConstant('{tmp}'),
              SW_SHOW, ewWaitUntilTerminated, Status) then begin
    Result := 'Не удалось запустить Visual C++ x64. ' + SysErrorMessage(Status);
  end else begin
    Log('Kadr VC++ x64: exit ' + IntToStr(Status));
    case Status of
      { Setting Inno's NeedsRestart can silently reboot a /VERYSILENT installation. }
      3010, 1641:
        Result := 'Перезагрузите Windows после установки Visual C++ x64 и снова запустите установку Кадра.';
      1223, 1602, -2147023673, -2147023294:
        Result := 'Установка Visual C++ x64 отменена. Для движка требуется подтверждение администратора.';
      0, 1638, -2147023258: begin
        { Another installer may have installed a newer version in the meantime. }
        if not VCRuntimeReady then
          Result := 'Не найдены рабочие библиотеки Visual C++ x64. Восстановите пакет Microsoft и повторите установку.';
      end;
    else
      Result := 'Ошибка установки Visual C++ x64. Код ' + IntToStr(Status) + '.';
    end;
  end;
  if Result <> '' then Log(Result);
end;
