# Fuzzing、崩溃 triage 与漏洞根因

用于从可执行文件、库、协议解析器或源码构建的 harness 中发现崩溃，并把崩溃整理成可复核的根因结论。Fuzzing 会产生不可信输入和真实进程执行，只能在获授权的本地、容器或隔离虚机中进行。

## 先定义 fuzz 单元

不要直接把整个程序当作 fuzz 目标。先写清：

- 被测函数或协议边界；
- 输入格式和最大长度；
- harness 如何处理“解析成功/失败”；
- 是否禁止网络、文件写入、子进程和硬件访问；
- 语料、字典、超时和内存上限；
- 唯一可接受的崩溃分类。

记录 harness、目标二进制、编译参数和语料的 SHA-256。没有 harness 的随手 `fuzz` 容易只测到 CLI 参数错误，不能作为代码路径覆盖证据。

## 选择 fuzz 方式

优先按目标形态选择，而不是先选工具：

| 目标 | 合适方式 |
|---|---|
| 可编译的 C/C++ 解析函数 | libFuzzer 进程内 fuzz；必要时 AFL++ persistent mode |
| 只接受文件输入的程序 | AFL++ `@@` 文件模式，先用最小合法样本验证覆盖 |
| TCP/UDP 协议解析器 | 本地 mock 服务或提取的 parser harness；禁止直接打外部设备 |
| Android native 库 | 单独抽取 JNI 入口或可调用函数，在隔离环境中建立最小 harness |
| 固件中的用户态库 | 解包后对函数/格式解析器做独立 harness；不要把未知镜像直接挂载到主机 |
| 内核/驱动 | 只在可恢复的虚拟机和专用 harness 中；本 skill 默认不提供内核利用流程 |

## 构建与运行

### libFuzzer

```bash
clang -g -O1 -fno-omit-frame-pointer \
  -fsanitize=fuzzer,address,undefined \
  harness.c target_parser.c -o harness

mkdir -p work/<case>/derived/fuzz/corpus
./harness work/<case>/derived/fuzz/corpus \
  -max_total_time=900 \
  -timeout=5 \
  -rss_limit_mb=2048 \
  -artifact_prefix=work/<case>/evidence/crashes/
```

至少准备一个合法最小样本和若干边界样本。没有 corpus 时先把一个已知可解析输入放入 corpus，确认 `harness -runs=1` 能正常退出。

### AFL++

```bash
CC=afl-clang-fast \
CFLAGS="-g -O1 -fno-omit-frame-pointer -fsanitize=address,undefined" \
  make

mkdir -p work/<case>/derived/fuzz/input
cp seed.bin work/<case>/derived/fuzz/input/

AFL_SKIP_CPUFREQ=1 afl-fuzz \
  -i work/<case>/derived/fuzz/input \
  -o work/<case>/derived/fuzz/output \
  -m 2048 -t 5000 -- ./harness @@
```

用 `AFL_NO_UI=1` 输出可保存日志；不要在没有资源和时间上限的情况下启动长时间 fuzz。并行 worker 要分别记录 CPU、内存、实例编号和停止条件。

### 语料整理

```bash
afl-cmin -i work/<case>/derived/fuzz/input \
  -o work/<case>/derived/fuzz/input-min -- ./harness @@

afl-tmin -i path/to/crash \
  -o work/<case>/derived/fuzz/crash-min -- ./harness @@
```

语料最小化和崩溃输入最小化是两种不同操作。`afl-cmin` 减少语料，`afl-tmin` 减少单个崩溃输入；不要用前者替代后者。

## 崩溃 triage

### 1. 先判断是否可复现

在相同目标、相同环境变量和相同输入下至少连续复现三次：

```bash
ASAN_OPTIONS=abort_on_error=1:symbolize=1:detect_leaks=0 \
  ./harness crash-input
```

记录：

- 目标/harness SHA-256；
- 输入 SHA-256 和大小；
- sanitizer 类型；
- 信号、退出码；
- 完整日志；
- 运行时长、内存限制和环境变量。

不能稳定复现的输入标记为 `flaky`，不能直接写成漏洞。

### 2. 去重

用 `scripts/crash-triage.py` 对日志做第一轮归一化：

```bash
python3 scripts/crash-triage.py work/<case>/evidence/crashes \
  --json work/<case>/evidence/crashes.json
```

去重键优先使用：

1. sanitizer 类型；
2. 第一个项目内栈帧；
3. 相对源码位置或函数偏移；
4. 访问类型和错误类别。

不要只按崩溃地址去重；ASLR、不同构建和不同调用方会让同一个 bug 出现多个地址。

### 3. 根因定位

按顺序做：

1. 用符号化栈找到项目内第一个帧，而不是只看 libc 顶层；
2. 将崩溃输入与源码/反汇编位置对应；
3. 用最小输入确认越界长度、生命周期、类型混淆或未初始化状态；
4. 找到引入行为的代码点，并区分触发器、缺陷点和最终影响；
5. 用修补版、断言或受控实验验证根因解释；
6. 把“可稳定崩溃”和“可利用”分开写。

建议命令：

```bash
llvm-symbolizer --obj=./harness <addr1> <addr2>
gdb -q --args ./harness crash-input
r2 -A -q -c "aaa; afl; pdf @ sym.<function>" ./harness
```

静态二进制没有调试符号时，报告函数名必须写成 `sub_<地址>`，并注明 file offset、vaddr 或 RVA 视图。

## 根因结论的最低证据

每个 crash finding 至少包含：

- 输入哈希和可重复命令；
- sanitizer/signal 原始日志；
- 归一化栈或确定性偏移；
- 触发路径；
- 根因对应的代码/反汇编位置；
- 修复或补丁证据（如果有）；
- 对可利用性的谨慎判断和未验证前提。

只有崩溃日志、没有根因和影响分析时，只能写“发现未处理崩溃候选”，不能写“发现可利用漏洞”。

## 与当前 skill 其他模块的衔接

- Android、native `.so` 和通用 ELF/PE 先读 [ANDROID.md](ANDROID.md) 或 [BINARY.md](BINARY.md)。
- 崩溃涉及加密/签名代码时再读 [CRYPTO.md](CRYPTO.md)。
- 崩溃对应已知组件版本或补丁时，继续走 [CORRELATION.md](CORRELATION.md)。
- 固件中的解析器、协议栈或设备服务，先读 [FIRMWARE.md](FIRMWARE.md) 建立边界和证据。
