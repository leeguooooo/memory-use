# 全天录音记忆：技术方案

> 更新：2026-12-14 · 状态：memory-use 可选组件，已在 Mac 上用合成音频跑通

把一整天的录音变成每天一页记忆：谁在什么时候说了什么，答应了谁什么事，哪些事已经做完。用户是记性不好的人和阿尔茨海默症患者，他们要能翻到前几天发生过什么。

## 一、处理流程

```
录音设备（先 Mac / iPhone，后 ESP32 吊坠）
   │ 16 kHz 单声道
   ▼
① 说话人分段聚类   sherpa-onnx：pyannote segmentation-3.0 + 3D-Speaker CAM++ 中文声纹
   ▼
② 认人             每段声纹先和「人物声纹库」比对，认不出的按聚类结果建「未知说话人#N」
   ▼
③ 转写             SenseVoice（中文、粤语、英语、日语）
   ▼
④ 抽取             Claude：摘要、每个人说了什么、任务（负责人、截止日期、状态）、决定
   │               输入里带上历史未完成任务，新录音能把旧任务改成已完成
   ▼
⑤ 每日笔记         recordings/<年>/<日期>.md，和微信输入法纪要合在同一页，按时间排序
```

①②③ 全部本机运行，不联网；④ 只把文字发给模型，不发音频和声纹。

## 二、长期记忆放在哪

| 数据 | 存储 | 进 git 笔记库吗 |
|---|---|---|
| 声纹 | `~/.local/share/memory-use/voice/voices.db`（SQLite，权限 600） | 不进。声纹是生物特征数据 |
| 人物 | 同一个库的 `people` 表：名字、是否已命名 | 只进名字 |
| 任务 | 同一个库的 `tasks` 表：内容、负责人、提出人、截止、状态、每次变化的原话 | 进，写在每日笔记里 |
| 每段录音的转写 | `~/.local/share/memory-use/voice/out/<开始时间>.json` | 不进；加 `--transcript` 时原话折叠在每日笔记里 |
| 每日笔记 | memory-use 笔记库 | 进 |

### 声纹库怎么越用越准

- 录入：`memory-use voice enroll 婷婷 婷婷.wav`，每人可以录多段，匹配时用平均声纹（做法参考 Omi 的 `person_pool.py`）。
- 认人：每个 1.5 秒以上的片段单独比对。最高分不低于 0.65，并且领先第二名 0.05 以上，才认作这个人。
- 自动补充声纹：只有相似度不低于 0.75 的匹配才把这次的声纹加进库。认得不太确定的不加，否则一次认错会污染平均声纹，下次错得更多。原型里实际出现过：阈值 0.55、每次都加时，第二天所有人都被认成了瑞德。
- 一段录音里两个声音不会被认成同一个人。
- 认不出的声音存成「未知说话人#N」，N 永不复用。你说一次「#1 是老张」（`memory-use voice label 未知说话人#1 老张`），声纹、已有任务的负责人、旧录音里的名字一起改过来，以后再听到就直接认出。

### 任务怎么跨天更新

每次抽取时，把库里还没完成的任务（编号、负责人、截止日期、内容）一起发给模型。模型发现这段对话在说某个旧任务，就返回那个编号和新状态，比如第二天瑞德说「报表昨天已经发了」，第一天的 #1 变成已完成，原话记进这个任务的历史。每日笔记最后一节「到这天还没完成的事」按当天结束时的状态列出，不会把以后的事提前列进来。

## 三、选型

| 环节 | 选用 | 理由 | 备选 |
|---|---|---|---|
| 分段、聚类、声纹 | sherpa-onnx 2.0.4 + CAM++ 中文模型（27 MB） | 不依赖 PyTorch，`pip` 一条命令装好；同一套代码能上 iOS、Android、树莓派 | FunASR + 3D-Speaker（PyTorch，中文会议准确率更高，见 3D-Speaker 公布的 DER 对比） |
| 转写 | SenseVoice int8（228 MB） | 中文好、快，sherpa-onnx 直接支持 | FunASR Paraformer（带时间戳和标点） |
| 抽取 | Claude（`claude -p` + JSON Schema 结构化输出） | 本机已登录，不用另配 key | 本地模型（Ollama），换掉 `extract()` 一个函数 |
| iPhone 端 | FluidAudio（Swift + CoreML，跑在神经引擎上） | 支持中文 SenseVoice、Paraformer | WhisperKit + SpeakerKit |

调研过的同类开源项目：

| 项目 | 和我们的关系 |
|---|---|
| [Omi](https://github.com/BasedHardware/omi)（MIT，活跃） | 最接近：吊坠 → 手机 → 后端，有跨天声纹识别（pyannote wespeaker embedding + 余弦阈值 + 自动录入）和 LLM 抽取记忆、待办。后端依赖 Firebase 和 GPU，太重，参考它的做法和 prompt |
| [omiGlass](https://github.com/BasedHardware/omi/tree/main/omiGlass)（MIT） | XIAO ESP32-S3 Sense 固件，ESP32 路线照它做 |
| [Owl](https://github.com/OwlAIProject/Owl)（MIT，2024-03 后停更） | XIAO ESP32-S3 采 16 kHz、AAC 编码、蓝牙传 iPhone；只认佩戴者本人 |
| [screenpipe](https://github.com/screenpipe/screenpipe) | 桌面录制，CAM++ 声纹 + 用日历参会人给说话人起名，思路可借；许可证已改为商业许可，不拷代码 |
| [Graphiti](https://github.com/getzep/graphiti)（Apache-2.0） | 时序知识图谱，人、任务、承诺随时间变化，规模大了以后替换 `tasks` 表的候选 |

## 四、现状

代码在 memory-use 仓库：核心 `scripts/recordings.py`（只用标准库，生成日期文件），录音组件 `voice/vm.py`（自带 venv，约 400 行）。

```sh
memory-use voice setup                          # 建 venv、下载模型，约 300 MB
memory-use voice enroll 婷婷 婷婷.m4a            # 录入声纹
memory-use voice process 会议.m4a --start 2026-12-15T10:00   # 认人、转写、抽取，写进当天笔记并提交
memory-use voice label 未知说话人#1 老张          # 给未知声音起名，笔记跟着改
memory-use voice people | tasks                 # 人物和声纹数量 / 没完成的任务
```

非 16 kHz WAV（m4a、mp3 等）用 ffmpeg 自动转换。

测试数据是用 macOS 中文语音合成的两天会议（`voice/tests/make_test_audio.sh` 生成，`voice/tests/run_two_days.sh` 跑完整流程）：

- 第一天：婷婷、瑞德已录入声纹，老张没录。3 个人、7 句话，每句的说话人都对，老张被标成「未知说话人#1」。
- 起名：`label 未知说话人#1 老张`。
- 第二天：老张（相似度 0.85）、瑞德（0.97）直接认出；新来的测试同事是新声音，被标成「未知说话人#2」。
- 抽取：第一天生成 5 个任务；第二天的对话把 #1、#2 改成已完成，#4 的内容更新为「原因已查到，今天修」，新增 #6。
- 处理速度：23 秒的第二天录音，分段、认人、转写在本机（Apple Silicon，16 GB）用 2.4 秒；抽取一次 9.7 秒，基本是等模型返回。

## 五、已知问题

- **只测过合成语音。** macOS 的 Reed 和 Eddy 两个男声相似度 0.85，比真人之间高得多，阈值（聚类 0.5、认人 0.65、补充 0.75）都要拿真实录音重新调。下一步需要你录一两场真实会议，最好有人工标注的「谁在几秒说话」，用来算准确率。
- **合成男声的转写错误多**（「金币数值」听成「监病数值」）。抽取时模型会把听不清的词标出来，不会瞎猜，但真实录音的准确率还要实测。
- **两人同时说话、远场、背景噪声**都还没测。
- 任务的显示文本用的是最新版本，旧日期的页面里也会显示后来补充的说明。

## 六、设备路线

1. **Mac**（现在）：开会时用 Mac 录，事后跑 `vm.py`。验证准确率。
2. **iPhone**：App 后台持续录音，本机跑 VAD 只留有人说话的部分，回家连上 Wi-Fi 把音频传到家里的 Mac mini 处理。耗电要实测。
3. **ESP32-S3 吊坠**：照 omiGlass / Owl 的 XIAO ESP32-S3 Sense 方案，I2S 麦克风 + TF 卡；设备上做 VAD 和 Opus 编码（16 kHz 单声道，和微信输入法录音笔同参数），回家用 Wi-Fi 上传，或者经蓝牙交给 iPhone。续航目标一整天。
4. **Apple Watch**：系统限制后台长时间录音，只做「记一句」的快捷入口。

## 七、隐私和同意

- 被录音的人要知道并同意；给阿尔茨海默症患者用，还要家属同意。各地法律要求不同，要单独确认。
- 声纹只存本机，文件权限 600，不进 git，不发给模型。
- 原始音频处理完保留 N 天后删除（N 待定）。
- 发给模型的只有转写文字；要完全离线时，把抽取换成本地模型。

## 八、下一步

1. 用真实会议录音调阈值，算说话人准确率和转写准确率。
2. 人物页：每人一页，写关系、最近一次见面、还欠着的事。
3. iPhone 录音 App，然后 ESP32 吊坠。
