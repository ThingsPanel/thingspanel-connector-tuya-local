# ThingsPanel Tuya 本地计量插座接入插件

在 ThingsPanel 中直接采集已获授权的 Tuya 单路计量插座状态、电流、功率和电压。无需 Home Assistant，也无需把原厂云账号、云密钥或设备 local key 放入普通租户接入表单。插件通过设备局域网的加密会话读取数据。

## 适用设备及数据

适用于业主已核实设备采用 Tuya LAN 3.5 协议，且当前产品 ID（PID）、固件和以下数据点与 [Tuya 计量插座标准定义](https://developer.tuya.com/en/docs/iot/product-standard-function-introduction?id=K9tp15ceh63gr) 一致的单路计量插座。不同 OEM 品牌、PID、固件可能采用不同 DP 编号或倍率，不应直接套用。

| ThingsPanel 字段 | Tuya DP | 单位及换算 |
| --- | --- | --- |
| `output` | 1 | 开关状态，1=开、0=关 |
| `current` | 18 | A，原始 mA / 1000 |
| `power` | 19 | W，原始值 / 10 |
| `voltage` | 20 | V，原始值 / 10 |

本版本提供以上监测数据。原厂 DP1 有开关写入能力，但本版本不下发控制、倒计时、校准或固件升级，也不把 DP17 增量电量冒充累计电量。不要用于车充、重要负载的控制或其他未核实型号。

## 使用流程

1. **准备业主授权信息。** 在自己的已授权 Tuya Developer Platform 项目中关联拥有设备的 SmartLife/Tuya App 账号，用 [官方设备查询流程](https://support.tuya.com/en/help/_detail/Kf9vpx3t5qgpl) 获得该设备的 device ID 和 16 字节 local key。按照 [官方设备信息 API](https://developer.tuya.com/en/docs/cloud/7d3f13ae55?id=Kb2rzcwpmvaci) 核对设备身份，再通过产品功能定义核对 PID、真实固件、数据点/倍率和 3.5 协议。不要借用其他用户或第三方 App 的权限。确保使用自己的项目资格，见下文。
2. **部署插件。** 在 ThingsPanel 1.4.10 的插件管理，使用正式安装目录及 `env_user` 安装配置。由管理员填写以下信息，限定为本人设备、一个固定授权租户、一个实例。仅使用经过审阅的运行时 Secret 机制。
3. **生成接入引用。** 管理员本地运行 `openssl rand -hex 32` 生成随机 64 位十六进制字符串，保存到 `TUYA_OWNER_REFERENCE_SECRET`，私下交给对应授权租户使用。它不是设备密钥，也不作为可信租户身份。
4. **在该租户创建服务接入。** 选择 `tuya-local`，填写 `owner_reference` 与确认 `owner_metadata_confirmed=true`。发现设备并绑定，按上表创建/选择匹配的物模型遥测字段（Number）。无需在租户表单输入 device ID、设备地址或 local key。
5. **核对数据。** 平台当前值及历史数据应与实际插座显示一致；核对单位和倍率、在线状态。若设备离线、身份或映射不匹配，检查设备真实版本、凭据和允许的局域网地址。

### 管理员安装配置

| 配置名称 | 说明 |
| --- | --- |
| `TUYA_OWNER_HOST` | 设备固定私有 LAN IP；使用 TCP 6668，管理员部署须配置明确 `TUYA_ALLOWED_CIDRS`（不能为 /0） |
| `TUYA_OWNER_DEVICE_ID_SECRET` | 业主授权设备 ID，secret |
| `TUYA_OWNER_LOCAL_KEY_SECRET` | 业主授权 16 字节设备 local key，secret |
| `TUYA_OWNER_PRODUCT_ID` | 经核实的 PID |
| `TUYA_OWNER_MODEL` | 经核实的单路计量插座型号 |
| `TUYA_OWNER_FIRMWARE` | 经核实的固件版本 |
| `TUYA_OWNER_PROFILE` | 固定填 `metering-socket-20240621-dp1-18-19-20-v35`，确认 DP 定义完全一致 |
| `TUYA_OWNER_TENANT_ID` | 唯一授权 ThingsPanel 租户 ID |
| `TUYA_OWNER_MODE` | `owner-self-hosted` |
| `TUYA_OWNER_REFERENCE_SECRET` | 管理员生成的随机接入引用，secret |

运行时每60秒读取一次，10秒设备超时，拒绝未授权地址与其他协议版本。运行时密钥只经管理员 Secret 注入，不进入普通 voucher、发现输出或公开安装配置。SDK 每次采样前后核验实际租户和设备绑定；撤权则停止数据发送。轮换设备密钥或接入引用时，通过管理员安装配置更新，而不是把密钥填到租户表单。旧版发现 API 只接收引用，持有泄露引用的其他租户可能看到已缓存的不透明设备标识；该引用不会授权采集或跨租户遥测。

## 开源及用户授权

本插件的自有代码使用 Apache-2.0。所依赖的 [tuyalan v0.3.0](https://github.com/cB-Sigma/tuyalan/tree/98aa6ce4eba103f55175a6d2b4ebfb20fa46798d) 为独立开源 LAN 协议实现；此 LAN 协议并非厂商公开规范，不代表厂商认证。

Tuya [开发者资格](https://support.tuya.com/en/help/_detail/K9zsouaplymo6) 允许个人和企业开发者使用云开发，[官方云服务定价](https://developer.tuya.com/en/docs/iot/membership-service?id=K9m8k45jwvg9j) 说明试用版限个人或调试、不得商用。本插件本地运行，不调用 Tuya 云或代管云凭据。用户需依据自己的账号项目和使用资格合法取得设备密钥，软件许可证不替代厂商服务许可。

## 验证

已通过 ThingsPanel 1.4.10 原版隔离平台上的合成设备接入、当前及历史数据、在线、撤权和解绑验证。具体产品型号、固件和现场网络的兼容性按上述实际设备核对流程确认。详细验证范围见 [验收说明](docs/acceptance-v1410.md)。

开发者构建：Go 1.22，`go test -race ./...`、`go vet ./...`、`go mod verify`。安装配置示例为 `plugin-catalog-entry.example.json`；`device-connector.yaml` 仅保留基础部署清单，不能替代正式 signed catalog 的 Secret 配置合同。
