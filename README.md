# LilyPatch 基础内容源

本目录用于维护 TH07、TH08、TH09、TH095、TH14 和 TH15 的翻译，按目标版本生成 `lilypatch.<game>.db`。日常建库读取 `content/<game>/` 中的自有资源与锁定清单。TH08、TH09、TH095 各自的目标身份及原资源说明由补丁源码仓导出，放在 `contracts/`。共享 SQL 位于 `patch-core/schema/content-package-v2.sql`。

## 构建

在仓根的 PowerShell 中执行相应作品的命令。使用 Python 3.10 或更新版本。TH07 和 TH09 需要将已编译的 LilyPatch 工具 `patch-core-package-tool.exe` 放入 PATH。TH14 还需 `sqlite3.exe` 和 PowerShell 7。

```powershell
$packageTool = (Get-Command patch-core-package-tool.exe).Source
python content/th07/tools/content.py base --tool $packageTool --work build/th07/objects --output build/th07/lilypatch.th07.db
python content/th09/tools/content.py base --contract contracts/th09.json --tool $packageTool --work build/th09/objects --output build/th09/lilypatch.th09.db
python content/th08/tools/base_content.py --contract contracts/th08.json --output build/th08/lilypatch.th08.db
python content/th095/tools/build_candidate_db.py --contract contracts/th095.json --output build/th095/lilypatch.th095.db
pwsh -File content/th14/tools/build-source-content-db.ps1 -Sqlite (Get-Command sqlite3.exe).Source -OutputDatabase build/th14/lilypatch.th14.db -Force
python content/th15/tools/spell_names.py --build build/th15/lilypatch.th15.db
```

TH07 建库时也会复核 `packages/thpatch-skipgame/` 的锁和八个 ECL，打出的基础 DB 只含基础资源。DB 和校验用中间文件写入 `build/`。重新发布频道时使用补丁项目的签名和验收工具。

## 校订

TH08 的固定文字在 `content/th08/source/fixed-text-json/`。编辑后运行下面的刷新命令，再建库。TH14 和 TH15 的固定文字位于各自的 `fixed-text-json/`。TH095 可在 `content/th095/spell-corrections.json` 按核准符卡键校订，格式为 `{"target_id":"th095_0102a","entries":{"13":"寒符「Cold Snap」(寒潮)"}}`。

```powershell
python content/th08/tools/fixed_text_json.py --refresh-lock --contract contracts/th08.json
python content/tools/text_json_pairs.py --game th14 --refresh-lock
python content/tools/text_json_pairs.py --game th15 --refresh-lock
```

各作的原文、容量、来源和资源哈希由各自的锁约束。添加新的目标版本或资源位置时，由补丁项目核准并交接相应的版本说明。完整原生回归和首次从原游戏提取的流程在补丁项目中执行。

## 内容署名

TH07、TH08、TH09 和 TH095 的对应译文与译图来自 Touhou Patch Center 的简体中文贡献者，采用 CC BY-SA 4.0。LilyPatch 自译的诊断和联机文字单独署名，逐项来源与修改记录见 [TH07](content/th07/ATTRIBUTION.md)、[TH08](content/th08/ATTRIBUTION.md)、[TH09](content/th09/ATTRIBUTION.md) 和 [TH095 来源锁](content/th095/source/source-lock.json)。 [Touhou Patch Center 简体中文项目](https://www.thpatch.net/wiki/Patch:Lang_zh-hans) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)

TH14 和 TH15 的基础翻译来自 THWiki／喵玉汉化组，按 CC BY-NC-SA 3.0 提供。[CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/)
