# TH07 译文与译图来源

普通关、Extra及Phantasm对话正文、姓名、结局正文、音乐室曲名/评论和敌方符卡名称来自 [Touhou Patch Center 简体中文项目](https://www.thpatch.net/wiki/Patch%3ALang_zh-hans)，
作者为该站对应翻译页面的简体中文贡献者；各条目的作者及修订历史由原站记录。
已导入逐项比对官方主服务器的八份MSG、九份END、musiccmt.js、共享themes.js及spells.js翻译数据；不含第三方补丁代码。
逐作扩展Extra、Phantasm时，原有JSON及源身份保持不变，仅追加新文档与其原资源guard。

[官方服务器说明](https://www.thpatch.net/wiki/Touhou_Patch_Center%3AServers)声明，
该服务器的译文和图片与wiki内容采用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)。
本项目的对应译文和格式转换产物按同一许可提供，并保留上述来源与作者历史入口。
thcrap资源包仅为获取数据的便利途径，不替代内容作者及授权主体。

修改：把原jdiff转换为带精确原文位置核对的UTF-8声明式JSON；译文字句保持原样。
MSG1的一框长句重新分配至原有两行，保留全部文字和标点，以适应原显示宽度。
原脚本、控制指令和游戏二进制不导入发布源。缩短文本框的剩余原行由终端置空，
不删除控制流程。单行正文需要扩为两行时，由终端按原时刻、说话侧和固定第二行号补绘制记录，
原控制记录保持。不可编码的原位置不变标点保留原始字节，不做替换。
结局以相邻原正文行组成翻译组，原行号及全部原文共同核对；译文减少行数时仅缩短文字跨度，
原控制和空记录保留。运行时转义字面百分号、为两字节复制补齐奇数字节空格，译文源逐行不变。
不可变获取身份、精确原资源guard和派生身份见source/text-import-lock.json。
音乐室按原资源播放顺序从themes提取20首标题，替代musiccmt的占位标题，并沿原No.N标签
派生编号行；正文逐行保留，合法空行保留。原播放路径和原TXT不导入发布源，也不重排播放顺序。
141项敌方符卡名称沿源ID及译文原样保存至spells.json；逐ID原文由精确原ECL解码核准，
同一名称用于战斗HUD和Result。转换与原guard/来源证据见source/fixed-import-lock.json，
原ECL及第三方执行逻辑不导入此文本源。
自机12种Bomb名称与主菜单/Option/Key Config的29条说明来自同站stringdefs.js的逐项锁定快照。
其中三种同名Bomb沿用共享TH06键，其余采用TH07键；均与本作精确EXE原名核准，源译文保持原样。
敌方名与自机名集中在spells.json，菜单说明归hardcoded.json；获取身份与原guard仍留fixed-import-lock.json。
Result角色名、统计格式串、角色切换说明及游戏窗口标题亦来自同一官方stringdefs快照，归hardcoded.json。
统计标题沿原第一列位置补空格，并采用锁定的英文Header条目；数值行原ASCII格式串保留，角色名另核原guard。
窗口标题采用官方th07条目并附回原精确英文版本后缀。派生规则和原文证据留在fixed-import-lock，不改原成绩数据。
此为源码维护证据，不作为内容DB内嵌说明；公开发布README须人工维护来源和许可。

24份ANM译图及Phantasm解锁提示亦来自上述Touhou Patch Center简体中文项目，25份素材均与官方服务器逐字节比对。
作者为原站相应翻译/图片页面的贡献者，图片与派生完整译图沿用同一CC BY-SA 4.0许可。
原始授权快照保存在source/image-snapshots，完整交付图保存在source/complete-images；获取URL、长度和SHA-256逐项锁定。
修改为：按本作精确ANM v2的精灵范围、原生色深、空源保留及覆盖/不透明混合语义，生成完整PNG画布；
Phantasm素材从PNG转换为原资源所需的640×480 baseline RGB JPEG（quality95、无色度下采样）。
不按语言或英文区域裁图，不修改动画脚本、精灵表或游戏原档案；原ANM及单独原图只留构建研究目录。
两份无原资源映射的ti_boss辅助素材保持研究候选，未导入或交付。派生与原资源/像素guard见images/th07_100b.json及完整图source-manifest.json。

129项异常/设备诊断的中文由LilyPatch针对精确原游戏文字翻译，属本项目新增贡献，按CC BY-SA 4.0提供；
这部分不归于Touhou Patch Center译者。原英文标签/API/格式参数和控制序列保留，两个原文相同状态词亦保留。
位置及原文guard见source/diagnostic-import-lock.json，交付追加到hardcoded.json；不交付游戏执行代码或完整EXE。
