# MusicManager — Win11 本地音乐库审计与安全清理工具

面向"见歌就下、不知道库里有啥"的混乱音乐库：
扫描 → 健康报告 → 分级审查 → 回收站删除 → 一键撤销。

## 下载（无需安装 Python）
到 [Releases](../../releases) 下载 `MusicManager-vX.X.X-win64.zip`，
解压后双击 `MusicManager.exe` 即可。支持 Win10 21H2+ / Win11 x64。
> 杀毒软件若误报（PyInstaller 打包常见），请添加信任。

## 快速上手
1. 选择音乐目录 → 自动扫描并弹出健康报告
2. 【自动安全】组已默认勾选（同目录同名 flac+mp3 只删 mp3，零误判）
3. 切换"删除模式：程序回收站"，点删除前需输入 `DELETE` 确认
4. 删错了？点"撤销上次删除"一键整批还原

## 核心特性
- **策略A** 同目录同名 flac+mp3 → 自动预选删 mp3
- **策略B** 跨目录标签归一化查重（全半角/标点/括号噪声）
- **策略C** 可选音频指纹查重（把 fpcalc.exe 放程序目录即可启用）
- **规则引擎** Live/DJ/Remix/翻唱/下载残留，内置可编辑正则
- **双回收站** 程序回收站（真·一键撤销）/ Windows 回收站
- 增量扫描（二次扫描毫秒级）、CSV 报告导出、空闲 CPU 占用 ≈ 0%

## 从源码构建
```powershell
git clone https://github.com/<你>/MusicManager
cd MusicManager
.\build.bat        # 需要 conda 环境 musicmgr，见 build.bat 头部配置
```

## 安全声明
- 默认只读预览模式；删除需输入 `DELETE` 二次确认
- 代码中不存在裸 `os.remove`，所有删除走回收站、可撤销
- 数据（music_manager.db / Trash）均存于程序目录，卸载即清理

## License
MIT
