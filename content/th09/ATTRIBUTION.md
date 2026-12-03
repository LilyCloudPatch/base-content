# TH09 内容来源与署名

MSG及结局翻译来自Touhou Patch Center的lang_zh-hans贡献者，沿用工作区已经核验的公共授权依据（用户2026-10-31明确跨作品复用）。公开来源为https://www.thpatch.net/wiki/Patch:Lang_zh-hans ，许可为CC BY-SA 4.0：https://creativecommons.org/licenses/by-sa/4.0/ 。thcrap补丁服务只作为获取途径，不替代内容作者或许可主体。

本轮保留30份已锁定MSG jdiff于source/thpatch-msg，并由一次性导入器生成source/msg的声明式UTF-8 JSON。原文取自精确1.50a资源，仅用于逐项guard/核对；游戏原资源不进入源码仓。源与派生内容身份见source/msg-lock.json，历史获取快照见research/source-lock.json。

派生只改变交付格式，不改写正文翻译；两处谐音译注保留完整源，按用户决定仅交付中文正文，用户另已实测thcrap此处不显示译注。窗口标题为自写翻译，来源独立。14份END结局原jdiff与声明式JSON另存source/thpatch-end、source/end及end-lock.json，同样保留命令/译文；675槽/745行离线通过。四张职员表译图同样来自上述贡献者及许可，原快照存source/thpatch-staff，完整派生图存source/complete-images；修改为按精确原资源精灵槽合成完整图，source/staff-lock.json记录来源及派生身份。音乐室、符卡和其他译图的后续导入见下文。

本文件为内部维护证据；未来发布仓README需面向使用者保留必要来源、署名、许可及修改说明，不复制内部工作区/构建记录。基础DB不嵌入本说明。

30条主菜单/Option/Key Config/未解锁音乐提示同样来自上述贡献者及许可，原stringdefs.js快照保留于source/thpatch-hardcoded。
从已锁定共享来源选取实际对应本作精确原文的30条译文，与自写窗口标题集中到hardcoded.json，正文沿用来源；
hardcoded-menu-lock.json记录来源身份与每条原文guard/静态定位。原thcrap地址索引仅用于研究，没有任何可执行补丁代码进入本项目或发行物。

音乐室另导入同一来源的19个曲名（themes.js）及119行说明（musiccmt.js），快照存source/thpatch-music，声明式源及独立锁为source/music与music-lock.json。派生仅整理为逐项原文/译文JSON并保留原编号前缀；英文与其余译文沿用来源，已进入基础DB及统一候选；音乐室已解锁曲目的本轮实机由用户确认正常。

符卡名称同样来自上述贡献者和公共许可，原spells.js保留于source/thpatch-spells。35条源译名经16份SHT逐槽原文核对，展开为source/spells.json的48条；13处相同原名的等级槽复用对应已有译名，身份及关联见spells-lock.json。该派生不改写译文或射击资源，已进入基础DB及统一运行时；格式、原生名称副本/来源/释放与中文居中离线通过；灵梦本轮符卡清单实机已获确认。

音乐室、Replay与Result的三张独立背景PNG同样来自上述贡献者和公共许可，快照存source/thpatch-menu；均为640×480的完整不透明图。派生仅移除冗余不透明alpha以保持原资源RGB PNG格式，全部RGB像素逐字相同，不从原游戏补图。完整交付存source/complete-images/title，menu-images-lock.json锁定快照/原资源/最终图/像素身份。其他稀疏ANM译图不适用此规则。

新增24张选人/暂停/战斗界面译图同样来自上述贡献者和许可，原快照存source/thpatch-ui，完整派生图存source/complete-images/ui。按本作精确原ANM精灵、空源保留和原格式量化合成，不修改脚本或原档案；25个位置独立锁定，其中result02两份原像素身份对应同一完整图。身份及派生记录见ui-images-lock.json。

新增30张普通/b变体角色立绘文字同样来自上述贡献者和许可，原快照存source/thpatch-cutin；完整图存source/complete-images/cutin，使用精确原ANM五个精灵及BGRA8888像素按空源保留/覆盖规则合成。cutin-images-lock.json分别锁定30份来源、原资源、定位和最终图；正常构建不读镜像或原档案，既有原英文及源译名不另改写。

105项诊断字段：29项来自既有thpatch/stringdefs快照，沿用上述贡献者与CC BY-SA 4.0；仅规范原生CRLF。另76项为LilyPatch先前自写TH07诊断译文的逐字原文复用，按本作精确EXE重新核准，TH09自有副本为source/diagnostic-reuse.json；自有贡献同采用CC BY-SA 4.0，不改变TH07源。diagnostic-lock.json分别记录来源及原文guard。为遵守仅译日文的用户约定，两项派生恢复原英文error : Sound及全角ＢＧＭ，原来源快照不变。

2026-11-01另补TH09专属DirectPlay初始化日志的LilyPatch自写译文（CC BY-SA 4.0），source/diagnostic-local.json仅译日文、保留DirectPlay及原CRLF；精确原文及RVA/长度/SHA-256见diagnostic-lock.json。现共106诊断字段，原29项thpatch及76项既有自有复用快照不变。

2026-11-01再补17项设备/错误日志的LilyPatch自写中文（CC BY-SA 4.0），与既有DirectPlay成功消息合为18项diagnostic-local.json自有源。仅译日文，保留所有原英文标识、%x/%X大小写及原控制字符；原文逐项取自已锁定TH09 1.50a，guard见diagnostic-lock.json。

2026-11-01三条联机状态说明为LilyPatch自写中文（CC BY-SA 4.0），仅译日文并保留原控制/英文范围；source/network-text-lock.json记录精确原文、UTF-8译文身份与本作静态定位，交付仍集中hardcoded.json。未修改联机行为或用户Replay元数据。
