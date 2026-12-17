[Setup]
AppId=KadrCourse015
AppName=Кадр
AppVersion=0.15
DefaultDirName={localappdata}\Kadr
DefaultGroupName=Кадр
PrivilegesRequired=lowest
SetupArchitecture=x64
OutputBaseFilename=KadrSetup
Compression=zip/1
ArchiveExtraction=full
WizardStyle=modern dark
WizardSizePercent=142,150
WizardResizable=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=no
DisableWelcomePage=yes
UsePreviousAppDir=no
UsePreviousSetupType=no
UsePreviousTasks=no
UsePreviousGroup=no
AllowNoIcons=yes
Uninstallable=RegisterApplication
CreateUninstallRegKey=RegisterApplication
CloseApplications=no
RestartApplications=no
SetupLogging=yes
ShowLanguageDialog=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Types]
Name: custom; Description: "Выбор компонентов"; Flags: iscustom

[Components]
Name: engine; Description: "Движок аудиоперевода"; Types: custom
Name: lab; Description: "Кадр Лаб"; Types: custom
Name: dialogues; Description: "Диалоги"
Name: fleurs; Description: "FLEURS"
Name: torrserver; Description: "TorrServer"

#define Apps "lab or engine"
[Files]
#include Stage + "\..\packages.iss"
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion; Components: {#Apps}; Excludes: "\infra\observability\*,\launch.py"
Source: "{#Stage}\infra\observability\*"; DestDir: "{app}\infra\observability"; Flags: recursesubdirs ignoreversion; Components: lab
Source: "{#Stage}\launch.py"; DestDir: "{app}"; Flags: ignoreversion; Components: {#Apps}; AfterInstall: CheckRuntime

; Only a successful runtime check supplies this mandatory file. Inno rolls back if it is missing.
Source: "{code:RuntimeConfig}"; DestDir: "{app}"; DestName: "engine-runtime.json"; ExternalSize: 1024; Flags: external ignoreversion; Components: {#Apps}; AfterInstall: ClearPending

[Icons]
Name: "{group}\Кадр Лаб"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-I -B ""{app}\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\bin\mpv.exe"; Components: lab; Check: not Portable
Name: "{group}\Движок аудиоперевода"; Filename: "{app}\runtime\python.exe"; Parameters: "-I -B ""{app}\launch.py"" --engine"; WorkingDir: "{app}"; Components: engine; Check: not Portable

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-I -B ""{app}\launch.py"""; Description: "Открыть Кадр Лаб"; Flags: postinstall nowait skipifsilent unchecked; Components: lab

[UninstallDelete]
Type: files; Name: "{app}\setup-check.log"

[Code]
type
  TMemory = record
    Length, Load: LongWord;
    TotalPhys, AvailPhys, TotalPage, AvailPage, TotalVirtual, AvailVirtual, Extended: Int64;
  end;

function GlobalMemoryStatusEx(var Status: TMemory): Boolean;
  external 'GlobalMemoryStatusEx@kernel32.dll stdcall';

var
  Choice, Verify: TWizardPage;
  LastProgressError, RuntimeFailure: String;
  Engine, Lab, Annotator, Dialogues, Fleurs, Server, Split, Consent: TNewCheckBox;
  Own, Existing: TNewRadioButton;
  AppDir, Storage: TNewEdit;
  StorageButton: TNewButton;
  Summary, Machine, Network: TNewStaticText;
  RuntimeStatus: TNewStaticText;

#include "VCRuntime.iss"

function Portable: Boolean;
begin
  Result := ExpandConstant('{param:PORTABLE|0}') = '1';
end;

function RegisterApplication: Boolean;
begin
  Result := (not Portable) and (WizardIsComponentSelected('lab') or WizardIsComponentSelected('engine'));
end;

function HasServer: Boolean;
begin
  Result := FileExists(ExpandConstant('{src}\{#TorrserverFile}'));
end;

function OwnOllama: Boolean;
begin
  Result := CompareText(ExpandConstant('{param:OLLAMA|private}'), 'existing') <> 0;
  if (not WizardSilent) and Assigned(Own) then Result := Own.Checked;
end;

function ModelPath(Param: String): String;
begin
  Result := ExpandConstant('{param:DATA|}');
  if (not WizardSilent) and Assigned(Split) then begin
    if Split.Checked then Result := Trim(Storage.Text) else Result := '';
  end;
  if Result = '' then Result := AddBackslash(WizardDirValue) + 'models';
end;

function LabelAt(Page: TWizardPage; X, Y, W, H: Integer; Caption: String): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.SetBounds(ScaleX(X),ScaleY(Y),ScaleX(W),ScaleY(H));
  Result.Caption := Caption;
end;

procedure Heading(Page: TWizardPage; Y: Integer; Caption: String);
var L: TNewStaticText;
begin
  L := LabelAt(Page, 0, Y, 530, 24, Caption);
  L.Font.Style := [fsBold];
  L.Font.Size := 11;
  L.Font.Color := $0082C9EF;
end;

function Box(Page: TWizardPage; X, Y, W: Integer; Caption: String; Checked: Boolean): TNewCheckBox;
begin
  Result := TNewCheckBox.Create(Page);
  Result.Parent := Page.Surface;
  Result.SetBounds(ScaleX(X),ScaleY(Y),ScaleX(W),ScaleY(22));
  Result.Caption := Caption;
  Result.Checked := Checked;
end;

function Radio(Y: Integer; Caption: String): TNewRadioButton;
begin
  Result := TNewRadioButton.Create(Choice);
  Result.Parent := Choice.Surface;
  Result.SetBounds(0,ScaleY(Y),Choice.SurfaceWidth,ScaleY(22));
  Result.Caption := Caption;
end;

procedure Browse(Sender: TObject);
var Field: TNewEdit; Path: String;
begin
  if Sender = StorageButton then Field := Storage else Field := AppDir;
  Path := Field.Text;
  if BrowseForFolder('Выберите каталог',Path,True) then Field.Text := Path;
end;

function Folder(Y: Integer; Value: String): TNewEdit;
begin
  Result := TNewEdit.Create(Choice);
  Result.Parent := Choice.Surface;
  Result.SetBounds(0,ScaleY(Y),Choice.SurfaceWidth-ScaleX(106),ScaleY(25));
  Result.Text := Value;
  StorageButton := TNewButton.Create(Choice);
  StorageButton.Parent := Choice.Surface;
  StorageButton.SetBounds(Choice.SurfaceWidth-ScaleX(96),ScaleY(Y-1),ScaleX(96),ScaleY(26));
  StorageButton.Caption := 'Обзор…';
  StorageButton.OnClick := @Browse;
end;

procedure UpdateControls(Sender: TObject);
var MB: Integer;
begin
  MB := 0;
  if Dialogues.Checked then MB := MB + 80;
  if Fleurs.Checked then MB := MB + 18;
  Summary.Caption := 'Наборы данных  ·  ' + IntToStr(MB) + ' МБ';
  Split.Enabled := Engine.Checked;
  Storage.Enabled := Split.Enabled and Split.Checked;
  StorageButton.Enabled := Storage.Enabled;
  Own.Enabled := Engine.Checked;
  Existing.Enabled := Engine.Checked and FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe'));
  Server.Enabled := Lab.Checked;
  if not Lab.Checked then Server.Checked := False;
  Consent.Checked := False;
end;

procedure InitializeWizard;
begin
  Choice := CreateCustomPage(wpWelcome,'КАДР    /    Состав установки','Выберите приложения, дополнительные наборы и место установки.');
  Heading(Choice,0,'Приложения');
  Engine := Box(Choice,0,27,200,'Движок аудиоперевода',WizardIsComponentSelected('engine'));
  Lab := Box(Choice,213,27,140,'Лаборатория',WizardIsComponentSelected('lab'));
  Annotator := Box(Choice,370,27,220,'Аннотатор (в разработке)',False);
  Annotator.Enabled := False;
  Heading(Choice,62,'Контрольные наборы');
  Summary := LabelAt(Choice,370,65,220,24,'');
  Dialogues := Box(Choice,0,89,500,'Диалоги     ·     8 сцен     ·     6 мин 20 с     ·     80 МБ',WizardIsComponentSelected('dialogues'));
  Fleurs := Box(Choice,0,114,520,'FLEURS     ·     160 записей чтения     ·     33 мин 50 с     ·     18 МБ',WizardIsComponentSelected('fleurs'));
  Heading(Choice,149,'Расположение');
  LabelAt(Choice,0,176,460,20,'Приложения и выбранные наборы');
  AppDir := Folder(198,WizardDirValue);
  Split := Box(Choice,0,232,490,'Хранить модели и кэш отдельно',ExpandConstant('{param:DATA|}') <> '');
  Storage := Folder(258,ExpandConstant('{param:DATA|{localappdata}\KadrData}'));
  Heading(Choice,298,'Локальная языковая модель');
  Own := Radio(325,'Установить собственную копию Ollama');
  Existing := Radio(350,'Использовать установленную Ollama 0.40.22 (локальный процесс)');
  Existing.Checked := CompareText(ExpandConstant('{param:OLLAMA|private}'),'existing') = 0;
  Own.Checked := not Existing.Checked;
  Server := Box(Choice,0,389,560,'Установить TorrServer для просмотра magnet-ссылок',WizardIsComponentSelected('torrserver'));
  Verify := CreateCustomPage(Choice.ID,'КАДР    /    Проверка перед установкой','Проверьте состав и условия запуска выбранных компонентов.');
  Heading(Verify,0,'Компьютер');
  Machine := LabelAt(Verify,0,30,565,125,'');
  RuntimeStatus := LabelAt(Verify,0,155,565,30,'');
  Heading(Verify,187,'Сеть и локальные службы');
  Network := LabelAt(Verify,0,220,560,130,'');
  Consent := Box(Verify,0,357,570,'Разрешаю установку TorrServer с указанными условиями',False);
  Engine.OnClick := @UpdateControls;
  Lab.OnClick := @UpdateControls;
  Split.OnClick := @UpdateControls;
  Server.OnClick := @UpdateControls;
  Dialogues.OnClick := @UpdateControls;
  Fleurs.OnClick := @UpdateControls;
  UpdateControls(nil);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = wpSelectComponents) or (PageID = wpReady);
end;

procedure AddChoice(var List: String; Checked: Boolean; Name: String);
begin
  if Checked then begin
    if List <> '' then List := List + ',';
    List := List + Name;
  end;
end;

function NextButtonClick(PageID: Integer): Boolean;
var Selected: String;
begin
  Result := True;
  if WizardSilent then exit;
  if PageID = Choice.ID then begin
    Selected := '';
    AddChoice(Selected,Engine.Checked,'engine');
    AddChoice(Selected,Lab.Checked,'lab');
    AddChoice(Selected,Dialogues.Checked,'dialogues');
    AddChoice(Selected,Fleurs.Checked,'fleurs');
    AddChoice(Selected,Server.Checked,'torrserver');
    Result := (Selected <> '') and (Trim(AppDir.Text) <> '') and
      (not (Split.Checked and Engine.Checked) or (Trim(Storage.Text) <> ''));
    if not Result then begin
      MsgBox('Выберите компоненты и укажите каталог.',mbError,MB_OK);
      exit;
    end;
    WizardSelectComponents(Selected);
    WizardForm.DirEdit.Text := Trim(AppDir.Text);
  end;
  if (PageID = Verify.ID) and Server.Checked and not Consent.Checked then begin
    MsgBox('Подтвердите выбор TorrServer или вернитесь и снимите флажок.',mbError,MB_OK);
    Result := False;
  end;
end;

function ComponentList: String;
begin
  Result := '';
  AddChoice(Result,WizardIsComponentSelected('engine'),'Движок');
  AddChoice(Result,WizardIsComponentSelected('lab'),'Кадр Лаб');
  AddChoice(Result,WizardIsComponentSelected('dialogues'),'Диалоги');
  AddChoice(Result,WizardIsComponentSelected('fleurs'),'FLEURS');
  AddChoice(Result,WizardIsComponentSelected('torrserver'),'TorrServer');
  StringChangeEx(Result, ',', ', ', True);
end;

procedure CurPageChanged(PageID: Integer);
var Free, Total: Int64; Info, Notice: String; Memory: TMemory;
    Status: Integer; Output: TExecOutput;
begin
  if PageID <> Verify.ID then exit;
  Info := 'Windows x64    ·    ' + WizardDirValue + #13#10;
  if GetSpaceOnDisk64(ExtractFileDrive(WizardDirValue)+'\',Free,Total) then
    Info := Info + 'Свободно на диске приложения    ' + IntToStr(Free div 1073741824) + ' ГиБ' + #13#10;
  Info := Info + 'Состав    ' + ComponentList;
  Notice := 'Python и MPV будут загружены из выпусков GitHub.';
  if not WizardIsComponentSelected('lab') then Notice := '';
  RuntimeStatus.Caption := '';
  if WizardIsComponentSelected('engine') then RuntimeStatus.Caption := VCNotice;
  if WizardIsComponentSelected('engine') then begin
    Info := Info + #13#10 + 'Модели    ' + ModelPath('');
    Memory.Length := 64;
    if GlobalMemoryStatusEx(Memory) then
      Info := Info + #13#10 + 'Оперативная память    ' + IntToStr(Memory.TotalPhys div 1073741824) + ' ГиБ';
    Status := -1;
    if ExecAndCaptureOutput(ExpandConstant('{sys}\nvidia-smi.exe'),
       '--query-gpu=name,memory.total,driver_version --format=csv,noheader',
       ExpandConstant('{sys}'), SW_HIDE, ewWaitUntilTerminated, Status, Output)
       and (Status = 0) and (GetArrayLength(Output.StdOut) > 0) then
      Info := Info + #13#10 + 'Видеокарта, память и драйвер    ' + Output.StdOut[0]
    else begin
      Log('NVIDIA query, exit code ' + IntToStr(Status));
      if FileExists(ExpandConstant('{sys}\nvcuda.dll')) then
        Info := Info + #13#10 + 'Драйвер NVIDIA найден. Проверка CUDA и BF16 при установке.'
      else Info := Info + #13#10 + 'Для перевода нужен драйвер NVIDIA с CUDA.';
    end;
    if OwnOllama then Notice := 'Своя Ollama. Запросы только с этого компьютера. Облачные функции отключены.'
    else Notice := 'Выбран файл ' + ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe') +
      '. Кадр запустит свой локальный процесс. Настройки действующей службы сохранятся.';
  end;
  if WizardIsComponentSelected('engine') then
    Notice := 'Загрузка Python, библиотек и моделей с GitHub, Hugging Face и сайтов разработчиков. Для среды, моделей и кэша оставьте от 70 ГиБ.' + #13#10 + Notice;
  Consent.Visible := WizardIsComponentSelected('torrserver');
  if (WizardIsComponentSelected('dialogues') and not FileExists(ExpandConstant('{src}\{#DialoguesFile}'))) or
     (WizardIsComponentSelected('fleurs') and not FileExists(ExpandConstant('{src}\{#FleursFile}'))) or
     (Consent.Visible and not HasServer) then
    Notice := Notice + #13#10 + 'Недостающие наборы или TorrServer будут загружены с GitHub.';
  if Consent.Visible then Notice := Notice + #13#10#13#10 +
    'TorrServer запустится при открытии magnet-ссылки. В безопасном режиме управление доступно только на этом компьютере. Трекеры и участники раздачи могут увидеть ваш IP и идентификатор раздачи.';
  Machine.Caption := Info;
  Network.Caption := Notice;
  WizardForm.NextButton.Caption := 'Установить';
end;

function Available(Path: String): Boolean;
var Find: TFindRec;
begin
  Result := False;
  if (Length(Path) < 4) or (Copy(Path,2,2) <> ':\') or (Pos('"',Path) > 0) or
      (Pos('\..',Path) > 0) or FileExists(Path) then exit;
  if not DirExists(Path) then begin Result := True; exit; end;
  if FindFirst(AddBackslash(Path)+'*', Find) then begin
    try
      repeat
        if (Find.Name <> '.') and (Find.Name <> '..') then exit;
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
    Result := True;
  end;
end;

function RecognizedSelection: Boolean;
var Raw: String; Items: TArrayOfString; I: Integer;
begin
  Result := True;
  if not WizardSilent then exit;
  Raw := Lowercase(ExpandConstant('{param:COMPONENTS|default}'));
  if Raw = 'default' then exit;
  Items := StringSplit(Raw, [','], stExcludeEmpty);
  for I := 0 to GetArrayLength(Items) - 1 do begin
    Result := (Items[I] = 'lab') or (Items[I] = 'fleurs') or (Items[I] = 'dialogues') or
      (Items[I] = 'engine') or
      (Items[I] = 'torrserver');
    if not Result then exit;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var GPU: Boolean;
begin
  Result := '';
  GPU := WizardIsComponentSelected('engine');
  if not RecognizedSelection then Result := 'Указан неизвестный или недоступный компонент.'
  else if WizardSelectedComponents(False) = '' then Result := 'Не выбраны компоненты.'
  else if GPU and not FileExists(ExpandConstant('{sys}\nvcuda.dll')) then Result := 'Для движка требуется драйвер NVIDIA с CUDA.'
  else if RegisterApplication and RegKeyExists(HKCU64, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\KadrCourse015_is1') then
    Result := 'Кадр уже установлен. Для второй копии выберите отдельный каталог и режим /PORTABLE=1.'
  else if not Available(WizardDirValue) then Result := 'Укажите новый пустой каталог для установки.'
  else if GPU and not Available(ModelPath('')) then Result := 'Для моделей нужен новый пустой каталог.'
  else if GPU and (CompareText(RemoveBackslashUnlessRoot(ModelPath('')),RemoveBackslashUnlessRoot(WizardDirValue)) = 0) then
    Result := 'Выберите для моделей отдельную папку.'
  else if GPU and not OwnOllama and not FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe')) then Result := 'Не найдена Ollama.'
  else if WizardIsComponentSelected('torrserver') and
          (not WizardIsComponentSelected('lab') or
          (WizardSilent and (ExpandConstant('{param:ACCEPTP2P|0}') <> '1')) or
          (not WizardSilent and not Consent.Checked)) then Result := 'TorrServer требует лабораторию и явное согласие на P2P.';
  if (Result = '') and GPU then Result := EnsureVCRuntime;
end;

procedure ProgressLog(const S: String; const Error, FirstLine: Boolean);
begin
  Log('Kadr setup: ' + S);
  if Error and (Trim(S) <> '') then LastProgressError := S;
  if not Error and (S <> '') then WizardForm.StatusLabel.Caption := S;
end;

function NeedsVulkan: Boolean;
begin
  Result := not FileExists(ExpandConstant('{sys}\vulkan-1.dll'));
end;

procedure ClearPending;
begin
  DeleteFile(ExpandConstant('{app}\engine-runtime.pending'));
end;

function RuntimeConfig(Param: String): String;
begin
  { Inno expands the source during planning and again when it copies the file.
    Fail at the second expansion, before a missing-file dialog can offer Skip. }
  Result := ExpandConstant('{app}\engine-runtime.pending');
  if RuntimeFailure <> '' then begin
    Log('Kadr setup: abort before copying configuration');
    RaiseException(RuntimeFailure);
  end;
end;

procedure CheckRuntime;
var Args: String; Status: Integer;
begin
  LastProgressError := '';
  RuntimeFailure := 'Не удалось проверить приложение. См. журнал установки и setup-check.log.';
  Args := '-I -B -X utf8 ';
  if WizardIsComponentSelected('engine') then begin
    WizardForm.StatusLabel.Caption := 'Загрузка среды и моделей…';
    Args := Args + '-u -m provision --models "' + RemoveBackslashUnlessRoot(ModelPath('')) + '"';
    if not OwnOllama then Args := Args + ' --external';
  end else begin
    WizardForm.StatusLabel.Caption := 'Проверяем изолированную среду…';
    Args := Args + '"' + ExpandConstant('{app}\launch.py') + '" --check';
  end;
  if WizardIsComponentSelected('lab') then Args := Args + ' --lab';
  if not ExecAndLogOutput(ExpandConstant('{app}\runtime\python.exe'),Args,ExpandConstant('{app}'),SW_HIDE,ewWaitUntilTerminated,Status,@ProgressLog) or
     (Status <> 0) or not FileExists(ExpandConstant('{app}\engine-runtime.pending')) then
  begin
    ClearPending;
    if WizardIsComponentSelected('engine') then
      RuntimeFailure := 'Не удалось подготовить движок. ' + LastProgressError + #13#10 +
        'Проверьте журнал установки и provision.log в каталоге загрузок с суффиксом .kadr-cache.';
    Log('Kadr setup: runtime check failed. ' + RuntimeFailure);
  end else RuntimeFailure := '';
end;
