# D 公共层需求复核与实现核对

## 逐项功能说明

### D-F01 身份与权限

**账号与登录**

系统假设学校统一提供用户基础信息及初始账号，通过初始化程序导入数据库。本项目使用预置数据模拟这一过程，不提供自行注册、账号增删及密码找回功能。

用户通过账号密码登录，三个业务模块共享登录身份。登录有效期为8小时，允许多设备同时登录，退出仅使当前会话失效。

**角色与权限**

系统采用基于角色的访问控制（RBAC），初始设置八种角色。

| 角色 | 主要权限 |
|---|---|
| 管理员 | 全部业务权限及系统管理 |
| 学生 | 座位预约、签到、申请、报修、评价及个人记录管理 |
| 审批员 | 教室预约审批 |
| 派单员 | 分配维修工单 |
| 维修员 | 查看工单、执行维修 |
| 验收员 | 验收维修结果 |
| 监督员 | 接收超时升级通知 |
| 屏幕账号 | 获取指定自习室签到码 |

用户可同时拥有多个角色，权限取所有有效角色授权的并集。教师根据实际职责分配已有角色。

管理员可以新增、修改、停用角色，并为用户分配角色。权限支持全局、指定院系、指定教室三种作用范围。

**权限变更**

每次业务操作均校验当前有效权限，权限变更后无须重新登录。账号停用或会话失效后，用户无法继续操作。

管理员可以修改自身权限，但系统必须始终保留至少一名有效的全局权限管理员。

**典型场景**

- 审批员打开申请页面后被撤销审批权限，再点击同意时，系统拒绝操作，申请状态不变。
- 用户同时拥有学生和维修员角色，可以预约座位，也可以处理维修工单。
- 系统仅剩一名全局权限管理员时，撤销其管理权限的操作应被拒绝。

### D-F02 空间与座位主数据

**教室管理**

系统统一维护教室基础信息，包括唯一编号、名称、位置、归属、是否为自习室、登记状态及启用状态。

教室分为学校直属和院系所属两类，院系所属教室必须指定所属院系。

**座位管理**

每个座位必须属于一间已登记的教室。座位信息包括唯一编号、所属教室、插座类型、登记状态及启用状态。

座位编号全校唯一，注销或更改编号后，原编号不得重复使用。座位支持无插座、固定插座、导轨插座及两者兼有四种情况。

座位不可直接变更所属教室，需要先注销再重新登记。

**停用与注销**

停用表示暂时停止使用，可重新启用；注销表示永久退出使用，不可恢复。两种操作均保留历史记录。

教室仍有已登记座位时，不允许注销教室。停用教室后，其座位不可预约，但仍允许对该教室进行报修。

**维护权限与模块协作**

具有相应权限的管理员通过 M1 管理页面维护教室及座位资料，由 D 校验权限并统一保存。

若修改基础资料会影响尚未结束的座位预约，M1 应拒绝修改。开放时间、预约占用及维修限制由相应业务模块管理，D 不直接判断具体时段的可预约性。

**典型场景**

- 管理员注销座位 A001 后，重新登记其他座位时不得使用 A001。
- 教室内仍有一个已停用但未注销的座位，管理员无法注销该教室。
- 某教室因漏水暂停使用，学生不能预约该教室的座位，但仍可提交报修工单。
- 学生已预约明晚的座位，管理员尝试停用该座位，系统拒绝修改并保留原预约。

### D-F03 通知服务

**通知发起与投递**

M1、M2、M3 根据业务事件决定何时通知、通知谁以及邮件标题和正文。业务模块将收件人用户编号交给 D，D 查找邮箱，保存通知后由后台异步发送。系统仅使用电子邮件，测试时使用隔离的邮件服务器。业务操作无须等待邮件发出，投递失败或结果未知不撤销已经完成的业务。

**逐人记录与查询**

一条通知可有多个收件人，D 分别记录每个人的投递状态、尝试次数、最近尝试时间和原因。已登记用户的账号停用、邮箱缺失或地址无效时，仅该收件人投递失败，其他有效收件人仍可收到邮件。若用户编号不存在，D 拒绝整批请求，由业务模块核对名单。

原业务模块可查询自己发起的通知，有查询权限的管理员可在授权范围内查看投递结果。D 受理通知只表示已保存待办。邮件服务器确认接收后才记为“已提交投递”，不能据此判断邮件是否进入收件箱或已被阅读。

**自动重试与重复请求**

临时故障和投递结果未知时，D 对该收件人自动重试，两种情况共用同一额度。默认最多额外重试两次，即首次投递加两次重试。每条通知沿用受理时的重试设置。邮件服务器可能已经接收了结果未知的邮件，因此重试可能产生重复邮件。

邮件服务器确认接收或明确永久拒绝后停止重试。额度耗尽后，最后一次仍无法确认的记为“结果未知”，明确失败的记为“失败”，保留原因。

同一业务模块用相同请求编号和相同内容重复提交时，D 返回原通知及当前投递状态，不重复创建通知，也不重置尝试次数。同一编号改用不同内容时拒绝请求。

首次发送使用原正文。自动重发时，邮件末尾附上原业务编号和“如您已收到本通知，请忽略重复邮件。”提示。该提示只出现在发出的邮件中，不改写通知记录，也不重新执行原业务操作。

**典型场景**

- 教室维修导致座位预约取消，M1 通知受影响的学生。某位学生的邮箱无效，其他学生仍可收到邮件，已取消的预约不会恢复。
- 首次投递后连接中断，D 无法确认结果，自动重试。第二次出现临时故障，第三次邮件服务器确认接收，系统记录为“已提交投递”，不再重试。
- 默认设置下连续三次无法确认投递结果，系统保留“结果未知”及原因。业务模块重复提交原请求也不会触发第四次投递。

### D-F04 操作审计

**审计范围**

系统记录关键业务操作，包括座位预约、签到、预约取消、教室申请与审批、维修工单处理、系统配置及角色权限变更。普通页面访问和查询操作不纳入本轮审计范围。

**记录内容**

每条审计记录包含唯一审计编号、来源模块、操作时间、操作者、操作对象、业务编号、关联空间、操作类型、操作结果及摘要。

操作者区分为用户、系统和身份未知三类。操作结果分为成功、拒绝、失败和结果未知四类。

**记录管理**

审计记录创建后不提供修改或删除功能，在项目运行期间持续保留。

同一来源模块使用相同请求编号重复提交相同内容时，仅保留一条记录；内容不一致时拒绝请求。

**查询权限**

具有审计查询权限的管理员可以在授权范围内查看记录，支持按时间、用户、来源模块、业务编号、教室和操作类型组合筛选及分页查询。

各业务模块可以查询自身提交的审计记录。

**故障处理**

审计服务暂时不可用时，不影响原业务正常执行。业务模块持久保存尚未确认的审计记录，待服务恢复后自动补交，避免记录丢失或重复。

**典型场景**

- 学生因教室维修被取消预约，管理员可查到取消时间、关联预约、执行模块及取消原因。
- 审批员越权审批时，系统拒绝操作，并记录本次拒绝结果。
- 管理员修改用户角色后，系统保留操作者、操作对象、操作时间及处理结果。
- 审计服务中断期间，学生正常完成预约，服务恢复后自动补交审计记录。

## 实现核对表

### D-F01 身份与权限

基线为 `590c9bf`。有效全局权限管理员指账号与角色均启用、持有全局 `d.rbac.manage` 授权的用户。此项保护为本轮确认的新增规则。下表中的“通过”限于 D 本地测试，未覆盖真实多服务部署。

| 场景与预期 | 改动前 | 本轮处理 | 结果与证据（tests/d） |
|---|---|---|---|
| 初始化账号和八种角色，登录后 8 小时到期 | 已有预置数据与固定有效期 | 保留 | 初始化核对了 8 个角色和 10 个测试账号。登录有效期通过 `test_login_persists_session_and_returns_eight_hour_expiry` |
| 三个模块使用同一凭据识别用户 | D 已支持业务模块转发凭据 | 保留 | `test_trusted_module_can_forward_real_user_credential` 验证 D 端身份，待实际跨页面走查 |
| 两个会话分别登录，退出一个不影响另一个 | 按当前凭据撤销 | 保留 | `test_logout_only_affects_current_session_and_request_id_is_scoped_by_credential` |
| 停用账号或会话过期后拒绝操作 | 逐次校验账号和会话 | 保留 | `test_disabled_account_rejected_on_next_request`、`test_session_validity_boundaries` |
| 学生兼维修员可预约、维修，不能审批 | 汇总有效角色授权 | 新增组合检查 | 通过 `test_student_and_technician_grants_combine` |
| 按全局、院系和教室判定权限 | 已按空间归属判断 | 保留 | 通过 `test_user_scope_coverage_uses_real_space_ownership` |
| 审批员被撤权后用原凭据再审批 | D 逐次查授权，原测试只验证权限接口 | 通过 M1 管理入口撤销和恢复角色 | 原会话查待办和审批均返回 403，申请未变。恢复后原会话重新看到待办。见 test_revoked_approver_session_loses_access_and_recovers_without_login |
| 不能清空唯一管理员的角色、停用其角色或移除管理授权 | 三种变更均能提交 | D-S05 写事务提交前检查剩余管理员 | `test_last_global_admin_change_rolls_back` 三种情况均返回 CONFLICT，数据库快照不变 |
| 停用账号不能作为唯一接任人 | 可误将管理权限只留给停用账号 | 只计入启用账号与启用角色 | 通过 `test_disabled_account_cannot_be_last_global_admin` |
| 完成交接后可撤销自身权限，旧管理员不能重放历史管理请求 | 旧测试直接清空唯一管理员的角色 | 先授权接任人，保留撤权后拒绝重放的断言 | 通过 `test_current_identity_changes_and_permission_revocation_before_replay` |
| 两名管理员同时撤销自己的权限，最多一人成功 | 未检查剩余管理员 | 复用 D-S05 的事务锁，增加双连接竞争测试 | `test_two_admins_cannot_both_remove_themselves` 待 PostgreSQL 验证 |

**本轮验证范围**

- 本机 Docker Desktop 启动超时，项目配置的 PostgreSQL 连接失败。临时在测试进程中用内存 SQLite 替换隔离库，适配 UTC 时间、排序和 greatest，跳过 PostgreSQL 专有约束与事务锁。未改变仓库默认测试配置。修复前 4 个管理员保护用例均失败，修复后均通过。
- 使用上述临时环境运行 test_roles、test_identity、test_permissions、test_login、test_logout、test_get_identity、test_included_feature_permissions 共 292 项通过。另用 Node 运行 frontend.test.mjs、management.test.mjs 共 115 项通过。
- 在隔离的 PostgreSQL 测试环境中设置 APP_ENV=test 后，运行 `python -m pytest tests/d/test_roles.py tests/d/test_role_concurrency.py tests/d/test_permissions.py -q` 复验事务、并发与授权。之后在浏览器登录审批员账号，保持申请页面打开，由管理员另行撤权。用原页面提交审批并重新查询申请，核对请求被拒绝且状态未变。

### D-F02 空间与座位主数据

基线为 `590c9bf`。D-S06 提供查询，D-S07 接收维护请求。下表中的“通过”仅指 D 端本地测试。本轮补充两项回归测试，未改动主数据业务逻辑。

| 场景与预期 | 改动前 | 本轮处理 | 结果与证据（tests/d） |
|---|---|---|---|
| 院系教室必填有效院系，校管教室不填院系 | 已检查归属及院系记录 | 保留 | 通过 `test_invalid_values`、`test_department_create_and_destination_ownership_authority`、`test_unknown_references_do_not_leave_receipt_or_partial_changes` |
| 三模块按授权范围查询同一份教室、座位资料 | 已统一使用 D 的编号及权限范围 | 保留 | 通过 `test_all_operations_match_fixture_and_full_output`、`test_http_user_scope_and_system_scope_separate_for_all_peers`。测试在 D 端模拟三个调用来源 |
| 仅允许有权限的用户经 M1 维护，不能越权修改其他教室 | 已检查调用来源、身份和目标范围 | 保留 | 通过 `test_actor_guard_precedes_storage`、`test_scoped_manager_cannot_escape_existing_space_scope`、`test_http_full_contract_current_identity_and_guards` |
| 座位须属于已登记教室，修改座位时不能换教室 | 已校验教室状态，修改接口不接受所属教室字段 | 保留 | 通过 `test_parent_unregister_requires_all_seats_unregistered_even_if_disabled`、`test_invalid_values` |
| 支持无插座、固定、导轨、两者兼有，拒绝重复或未知标签 | 已支持上述组合 | 核对字段与读写结果 | 通过 `test_canonical_tags_and_valid_owner`、`test_invalid_values`、`test_all_operations_match_fixture_and_full_output`。按标签筛选待 PostgreSQL 复验 |
| 改号或注销后不得再用旧号，包括在另一间教室登记 A001 | 已保留当前与历史座位号 | 新增注销后跨教室复用 A001 的测试 | 通过 `test_unregistered_seat_code_cannot_be_reused_in_another_room` 和 `test_seat_lifecycle_permanent_codes_and_request_set_normalization`。复用返回 CONFLICT，未写入新座位 |
| 停用后可恢复，恢复教室不改变座位自身的停用状态 | 教室和座位分别保存启用状态 | 新增分别停用、重新启用的测试 | 通过 `test_room_and_seat_can_be_reenabled_independently` |
| 只要还有已登记座位，即使全部停用也不能注销教室 | 已按登记状态拦截 | 保留 | 通过 `test_parent_unregister_requires_all_seats_unregistered_even_if_disabled`。先注销全部座位后可注销教室，座位记录仍在 |
| 注销后不可恢复，历史资料保留 | 默认隐藏已注销记录，拒绝再次修改 | 保留 | 通过 `test_space_lifecycle_replay_preserves_first_result_and_query_history`、`test_seat_lifecycle_permanent_codes_and_request_set_normalization` |
| 已登记教室暂停使用后不可预约，仍可报修 | 原先只验证 D 状态 | 通过 M1 创建暂停开放的自习室，由 M3 上报 | 教室不可占用，报修后进入待派单。见 test_disabled_registered_room_accepts_report_but_not_reservation |
| 已有未结束预约，停用该座位应被拒绝 | M1 负责检查，D 统一存储 | 通过 M1 提交停用，复查主数据及原预约 | 返回 409，座位和预约均保留。见 test_seat_protection_and_last_approval_conflict_keep_original_booking |

**本轮验证范围**

- `test_master_maintenance_foundation.py` 中的必填项、无效值、标签与归属校验共 76 项通过。
- 沿用 D-F01 的临时内存 SQLite 测试环境，`test_master.py` 和 `test_master_maintenance.py` 共 136 项通过。未运行依赖 PostgreSQL JSONB 的 `test_filters_and_disabled_records`。
- 本机 Docker 引擎不可用。待在隔离 PostgreSQL 测试库中运行 `python -m pytest tests/d/test_master.py tests/d/test_master_maintenance.py tests/d/test_master_maintenance_foundation.py tests/d/test_master_maintenance_concurrency.py -q`，验证插座筛选、迁移、数据库约束与并发。M1、M3 场景须在真实服务中另行验证。

### D-F03 通知服务

基线为 `590c9bf`。本轮修改 D-S09 的后台投递逻辑，D-S10 沿用现有状态和原因字段，D-S12 保留原有的 0–5 次额外重试设置，默认 2 次。仍可重试时记录为 PENDING 并保留最近原因。历史上已经结束的 UNKNOWN 记录不会因本次修改而重发。

| 场景与预期 | 改动前 | 本轮处理 | 结果与证据（tests/d） |
|---|---|---|---|
| 业务模块提交收件人、标题和正文，D 异步投递 | 已分开受理与投递 | 保留 | `test_claim_is_durable_before_smtp_and_query_reports_completion` 通过。投递前能查到 SENDING，邮件服务器确认后才转为 SUBMITTED |
| 一名用户缺少邮箱、地址无效或账号停用，不影响其他有效用户 | 逐人记录失败 | 保留并检查名单错误 | `test_one_failed_recipient_does_not_hide_other_delivery` 和 `test_unknown_reference_is_atomic` 通过。不存在的用户编号使整批请求被拒绝 |
| 临时故障与结果未知共用额外重试次数 | 未知结果直接结束 | 两类情况按同一收件人的累计尝试次数安排重试 | `test_unknown_and_temporary_share_budget_across_replays` 通过。默认第 1、2 次后分别等待 5、10 秒，第 3 次按实际结果结束 |
| 额度耗尽仍无法确认时保留 UNKNOWN，永久失败不重试 | 未知结果不区分剩余额度 | 改为只在额度耗尽后结束未知投递 | `test_only_due_retries_and_acceptance_snapshot_limit`、`test_permanent_failure_never_retries` 通过，覆盖额外上限 0、2、5 |
| 多人通知中只重试未确认的收件人 | 未知结果不重试 | 逐人安排重试，沿用原邮件编号 | `test_each_recipient_has_independent_outcome` 通过。第一人只发一次，第二人重试成功 |
| 处理超时或回执保存失败，重试后旧回执不能覆盖新状态 | 超时转为 UNKNOWN 后停止 | 令牌过期后按结果未知处理，重试使用新令牌 | `test_expired_claim_retries_with_new_token_and_shared_limit`、`test_result_persistence_failure_waits_for_lease_then_retries` 通过。双连接竞争待 PostgreSQL 验证 |
| 同一来源重复提交原请求不新增通知、不重置次数，改内容则拒绝 | 已按来源和请求编号去重 | 补测重试等待期间及结束后的重复提交 | `test_unknown_and_temporary_share_budget_across_replays`、`test_changed_input_does_not_modify_original` 通过 |
| 原模块及有权限的管理员按范围查询 | 已校验来源和权限 | 保留 | `test_scope_on_send_and_direct_management_read`、`test_query_is_read_only_and_recipient_is_not_a_management_grant` 通过 |
| 维修取消后的邮件失败不恢复预约 | 预约由 M1 管理，D 只负责投递 | 未改动业务模块 | 待 M3、M1、D 联调：维修下架后使一位收件人投递失败，核对原预约仍为因维修取消，另一位收件人的投递独立完成 |

**本轮验证范围**

- 改动前针对重试时机、混合失败与多人投递运行 10 个用例，6 个失败。改动后沿用 D-F01 的临时 SQLite 环境，`test_notification_worker.py`、`test_notifications.py` 和 `test_mail_transport.py` 共 151 项通过。另有 87 项输入输出校验、62 项管理端测试通过。
- 补测重发提示：`test_retry_note_only_on_retransmission_with_full_length_body` 验证原正文满 2000 字时首发仍为原文，两次重发各附一次业务编号和提示。本机回环 SMTP 实验也逐封解析并核对了上述内容。
- 本机回环 SMTP 实验使用隔离测试账号和受控时钟。测试服务器首次读完正文后断开连接，第二次返回 451，第三次返回 250。三次请求的 Message-ID 相同，最终状态为 SUBMITTED。重复提交原请求并将测试时钟推进一天后未发生第四次发送。邮件服务器不会向外转发，实验不证明真实邮箱收件或自动去重。
- Docker 引擎不可用。隔离 PostgreSQL 环境下仍需运行 `python -m pytest tests/d -k "notification or mail_transport" -q`，检查数据库约束、迁移及多进程竞争。未完成四模块与 Mailpit 的联调。

### D-F04 操作审计

基线为 `590c9bf`，并对照了 M1、M2、M3 的复核分支。D-S11 负责接收和查询事件。业务模块负责在操作发生时记录结果，并在提交未确认时保留原请求号补交。

| 场景与预期 | 改动前 | 本轮处理 | 结果与证据（tests/d） |
|---|---|---|---|
| M1-F09、M3-F03 维修取消后可按预约编号查询 | 原来只在 D 模拟上报 | 实际上报、派单、开工后由管理员查 D | 查到一条 M1 系统取消记录，教室、结果、原因正确。见 test_repair_keeps_restriction_until_acceptance_and_preserves_other_sources |
| M2-F03 越权审批拒绝后可追溯 | M2 原先在排入审计前返回 | M2 独立保存拒绝待办并重试投递 | 非本级审批人重复提交同一请求，两次均返回 403，申请不变，D 仅一条拒绝事件。见 test_denied_approval_is_audited_once_without_advancing_application |
| M1-F01 经 D-S05 变更用户角色或角色权限后可追溯 | 变更有成功回执，原审计列表查不到 | 查询时将回执转换为 D 来源的审计记录 | `test_admin_changes_visible_once_after_audit_recovery` 修复前返回 0 条。修复后，修改用户角色与更新公共设置各显示 1 条，时间和操作者与回执一致。新增、修改、停用角色均通过 `test_role_lifecycle_audit_uses_stable_target_without_grants` |
| D-S11 暂时不可用，恢复后仍能查询管理变更 | D-S05、D-S12 已在业务事务中保存成功回执 | 复用持久化回执，不额外调用审计服务 | 模拟 S11 返回 503 时两种管理写入均成功，恢复后可查。两种操作共用原请求号也能区分。旧版本请求被拒后未生成虚假的成功记录 |
| M1-F04 预约成功后审计暂时不可用，恢复后只留一条记录 | M1 将预约与审计待办一并保存，后台按原编号核实及补交 | 核对 M1 的预约和补偿路径，模拟 D 提交前失败和提交后响应丢失 | `test_failure_before_commit_rolls_back_and_uncertain_commit_reuses` 通过。待联调时仅阻断审计写入，确认预约仍成功，恢复后同一预约仅有一条对应事件 |
| 相同来源和请求编号重放不重复写入，内容冲突拒绝 | 已按来源和请求编号区分 | 保留 | `test_same_request_changed_content_rejected_without_writes`、`test_source_namespaces_get_ambiguity_and_isolation` 通过 |
| 按当前权限过滤记录，普通用户不能凭操作者身份读取审计 | 已支持来源隔离和授权范围校验 | 将 D 的全局管理记录纳入同一套权限判断 | 模块无法查询其他来源。管理员权限缩小到院系后，看不到 D 的全局记录，按审计编号读取返回 403。通过 `test_admin_changes_visible_once_after_audit_recovery` |
| 支持组合筛选和分页，禁止修改、删除 | 仅提供 APPEND、GET、LIST | 合并查询后再排序、分页，保留只读限制 | `test_filters_half_open_time_window_and_read_only`、`test_pagination_ties_filters_subject_scope_and_tamper`、`test_http_contract_auth_health_and_no_private_fields` 通过 |

**跨模块复验与验证边界**

- M2-S04 → D-S11 已覆盖无审批权限和非本级审批人的 FORBIDDEN。审批人主动驳回属于正常业务决定，与越权操作分别记录。
- D 的管理回执只证明已成功的角色、权限和公共设置变更。失败或拒绝的请求没有成功回执。D-S11 能保存业务模块明确上报的四类结果，尚未证明各模块的全部失败和拒绝分支都会上报。
- 在临时 SQLite 环境运行 `tests/d/test_audit.py`，66 项通过。另有 50 项审计输入校验和 62 项管理端测试通过。已检查 PostgreSQL 查询编译，Docker 引擎不可用，尚未在真实 PostgreSQL 上运行迁移、约束和多连接并发测试。隔离测试库复验命令为 `python -m pytest tests/d/test_audit.py tests/d/test_audit_foundation.py tests/d/test_audit_concurrency.py -q`。

### 合并后复验

以上跨模块新增用例见 [HTTP 联调测试](../../tests/integration/test_journeys.py)。本次使用四个独立的本机 HTTP 服务、隔离 SQLite 库和本地 SMTP 接收器。D 的 897 项选定测试通过，覆盖原会话授权、末位管理员保护、主数据、通知重试和审计。临时适配仅用于测试，不改变生产数据库配置。SQLite 不支持 PostgreSQL 的事务锁、JSONB 和 SQLSTATE，未验证并发与迁移。原先的容器测试记录只对应当时的版本。
