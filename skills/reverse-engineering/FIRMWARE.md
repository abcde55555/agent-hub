# 固件、Bootloader、Secure Boot、基带与 SBOM

用于固件镜像、更新包、启动链和组件清单分析。默认只做静态提取和离线核验；不要把未知固件刷入真实设备，不要把未知文件系统直接挂载到宿主，不要通过 bootloader 绕过生产设备的安全策略。

## 先建立更新与启动拓扑

在解包前先记录：

- 厂商、产品、型号、固件版本、构建时间、下载来源；
- 镜像哈希和签名文件；
- 分区表、槽位 A/B、回滚机制；
- bootloader、kernel、DTB/DTBO、rootfs、vendor、modem、recovery 的关系；
- 是否存在增量更新、差分包、OTA payload、AVB/FIT/EFI 签名；
- 目标设备是静态样本的一部分，还是需要动态验证。

先读固件包里的元数据、manifest、`.json`、`.xml`、`.cfg`、`.env`、release notes，再决定解包路径。文件名不是证据，必须记录实际格式和偏移。

## 镜像识别与解包

```bash
file firmware.img
binwalk --signature firmware.img
binwalk -e -C derived/binwalk firmware.img
unblob firmware.img -o derived/unblob
7z l firmware.img
```

在一次性容器或隔离虚机中执行自动提取；Binwalk/Unblob 会调用外部提取器。不要把未知固件以 root 身份解包，也不要让解包产物直接进入宿主可执行路径。

分区镜像可进一步查看：

```bash
fdisk -l disk.img
parted -s disk.img unit B print
mmls disk.img
```

常见文件系统：

```bash
unsquashfs -d derived/rootfs extracted.squashfs
ubireader_extract_images firmware.ubi
ubireader_extract_files firmware.ubifs
debugfs -R 'ls -l /' rootfs.ext4
```

工具缺失时先运行 `bash scripts/recon.sh` 记录缺失项，不要用 `strings` 结果冒充成功解包。

## Bootloader

### U-Boot / FIT / device tree

```bash
strings -a bootloader.bin | grep -Ei 'u-boot|bootargs|bootcmd|fit|secure|verified'
dumpimage -l firmware.itb
dtc -I dtb -O dts -o derived/board.dts board.dtb
```

关注：

- `bootargs`、`bootcmd`、启动介质和 fallback；
- U-Boot environment 是否可写，是否存在冗余/恢复环境；
- FIT image 是否带签名节点；
- `bootm`/`booti`/`bootz` 的镜像校验是否启用；
- recovery、fastboot、串口和调试开关；
- rollback index、A/B 槽位和失败回退。

环境变量文件必须保存原始偏移、CRC 和来源镜像。无法确认 CRC/版本时，不要把修改后的 env 当作设备真实配置。

### UEFI

```bash
file firmware.fd
strings -el firmware.fd | grep -Ei 'SecureBoot|SetupMode|PK|KEK|dbx'
```

可结合 UEFITool、uefi-firmware-parser 等工具提取卷和模块。必须区分：

- 镜像里存在 Secure Boot 字符串；
- 镜像实际包含 UEFI Secure Boot 变量/策略；
- 实机运行时的 Secure Boot 状态已启用且策略生效。

三者不是同一结论。

## Secure Boot、Verified Boot 与完整性

### Android Verified Boot / AVB

```bash
avbtool info_image --image vbmeta.img
avbtool verify_image --image vbmeta.img
avbtool calculate_vbmeta_digest --image vbmeta.img
```

记录：

- `vbmeta` 描述符覆盖哪些分区；
- hash descriptor 与 hashtree descriptor；
- rollback index 和 flags；
- 公钥/证书链和 key ID；
- `dm-verity` 参数是否与分区匹配；
- 签名验证结果是否只针对静态镜像。

### FIT / U-Boot

```bash
mkimage -l firmware.itb
openssl dgst -sha256 -verify pubkey.pem -signature sig.bin payload.bin
```

需要核对公钥来源、签名覆盖范围、算法和 `required` 属性。只有签名字段不等于校验链完整：还要确认谁信任该公钥，以及跳过校验的条件是否存在。

### UEFI Secure Boot

记录 `PK`、`KEK`、`db`、`dbx` 和 `SetupMode`。不要仅凭镜像中存在证书或字符串就声称 Secure Boot 已启用。

### 完整性结论分级

| 结论 | 最低依据 |
|---|---|
| 观察到签名/验证代码 | 二进制字符串、导入、配置或反汇编证据 |
| 静态签名字段存在 | 镜像解析工具输出和签名覆盖描述 |
| 离线签名验证通过 | 公钥、签名、载荷和验证命令均记录 |
| 启动时实际强制校验 | 启动日志、寄存器/变量、设备状态或厂商文档，加上静态证据 |

没有第四级证据时，报告写“静态观察到/未观察到强制校验路径”，不要写“设备 Secure Boot 已开启”。

## 基带与通信固件

基带固件通常与主 SoC 固件分离，可能是：

- Qualcomm MBN/ELF 形式的 modem 镜像；
- MediaTek modem 分区或打包镜像；
- 独立通信处理器、DSP 或 MCU 固件；
- 厂商专有容器和签名格式。

先做文件格式和分区归属：

```bash
file modem.img
binwalk --signature modem.img
readelf -h modem.elf 2>/dev/null || true
strings -a modem.img | grep -Ei 'modem|baseband|qmi|mbn|version|signature'
```

关注：

- modem 版本和编译时间；
- 与 AP/主固件版本的兼容关系；
- 更新通道和对 modem 分区的写权限；
- 证书、签名和调试接口；
- 是否有非易失配置、IMEI/校准数据和敏感密钥。

不要从镜像中直接断言射频参数、运营商配置或基带漏洞。需要协议抓包、设备状态、厂商 advisory 或可复现的解析证据。

## SBOM 与组件清单

固件 SBOM 不能只列“扫描到的字符串”。每一项组件至少有：

- 名称；
- 版本；
- 版本证据（精确/估计/未知）；
- 文件路径和哈希；
- 来源（包数据库、ELF `.comment`、构建元数据、符号、厂商 manifest）；
- CVE 匹配状态；
- 许可证（如可确认）。

### 静态清点

```bash
syft scan dir:derived/rootfs -o cyclonedx-json=derived/sbom-cyclonedx.json
cve-bin-tool --directory derived/rootfs --offline -f json -o derived/cve-candidates.json
blint --help
```

`cve-bin-tool`、`blint` 的版本和参数按其本地安装核对；命令不可执行时记录为 `tool-unavailable`，不要伪造空结果。`blint` 适合二进制安全特性/清单补强，不替代 SBOM 和 CVE 路径验证。

包数据库优先于字符串：

```bash
find derived/rootfs -type f \( -name 'status' -o -name 'Packages' -o -name '*.list' \)
cat derived/rootfs/usr/lib/os-release 2>/dev/null
```

ELF 组件至少记录：

```bash
readelf -h libfoo.so
readelf -d libfoo.so
strings -a libfoo.so | grep -E 'GCC:|clang version|GLIBC_|OpenSSL_[0-9]'
```

### 版本证据等级

- **exact**：包数据库、厂商 manifest 或可验证的构建元数据；
- **estimated**：多个字符串/符号/行为特征一致，但缺正式包记录；
- **unknown**：只有组件名或模糊路径。

不要把固定候选匹配率、符号名或 CVE 候选数量写成固件真实漏洞数量。SBOM 是清点结果，不是 EN 18031 的合规结论。

## 固件证据与验收

每个重要结论至少保存：

- 原始镜像哈希；
- 解包命令、工具版本和退出码；
- 分区表、偏移和长度；
- bootloader/AVB/FIT/EFI 的原始输出；
- 组件版本证据；
- 签名/证书/公钥来源；
- 未解决项和需要动态验证的条件。

以下情况必须标记为未验证：

- 签名验证代码存在但未完成离线验证；
- 公钥来自镜像本身，无法建立外部信任；
- 只看到分区名，没有实际格式解析；
- 只通过字符串识别基带版本；
- 离线验证通过但不能证明目标设备启动时会拒绝未签名镜像。

与漏洞关联时继续读 [CORRELATION.md](CORRELATION.md)。
