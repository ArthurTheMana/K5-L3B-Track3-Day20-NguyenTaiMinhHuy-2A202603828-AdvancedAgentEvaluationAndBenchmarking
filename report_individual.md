# Report C-M1 — NguyenTaiMinhHuy-2A202603828

Frozen at `2026-12-04T16:13:19+07:00` · benchmark `tau2-bench-retail` @ `7c1e4b9a2f05` · harness `badb58227ee0` (git, dirty=False)

## 0. Pre-flight
- Benchmark pin verified: **True** (tree `f41886b8be0205b2…`)
- Harness matches instructor release `3f9d2c61b8a0`: **True**
- Dependencies match requirements.lock: **True** (Python 3.13.17)
- Slice checksums: retail_dev_task_ids.json=True, bfcl_fallback_task_ids.json=True, reference_score.json=True
- Pilot (3 tasks, n=1, cap $2): problems = none
- Fallback to BFCL multi-turn: **False** — Longest failure streak: 12.0 minutes; budget not exceeded.

## 1. Audit of the 60-trajectory calibration slice (Gate 1)
| audit_label | count | share |
|---|---|---|
| Valid | 38 | 0.6333 |
| Ambiguous-Instruction | 6 | 0.1 |
| Checker-Bug | 7 | 0.1167 |
| Simulator-Drift | 5 | 0.0833 |
| Env-Flake | 4 | 0.0667 |

Double audit (6 trajectories = 10 %): Cohen's κ = **0.3571**

| trajectory_id | primary_label | peer_label | final_label | rule |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Exclusion log (task level):

| id | reason | trajectories |
|---|---|---|
| retail_000 | Ambiguous-Instruction | traj_008 traj_040 traj_049 |
| retail_006 | Checker-Bug | traj_027 traj_032 |
| retail_007 | Ambiguous-Instruction | traj_010 |
| retail_011 | Ambiguous-Instruction | traj_033 traj_048 |
| retail_031 | Checker-Bug | traj_038 traj_046 traj_056 |

### TEAM NOTE 1 — Nhận xét cá nhân về kết quả audit

**Checker-Bug — `traj_058` (`retail_002`)**

Trong trajectory này, người dùng muốn trả lại Desk Lamp và yêu cầu hoàn tiền vào một thẻ tín dụng khác: `refund to your other credit card credit_card_9613863`. Kết quả `call_3` cho thấy đơn hàng `#W6332106` đã được giao và phương thức thanh toán ban đầu là `paypal_6828616`. Tuy nhiên, Agent gọi `return_delivered_order_items` tại `call_6` với `payment_method_id=credit_card_9613863`. Tool trả về `"status": "return requested"` và `"return_payment_method_id": "credit_card_9613863"`.

Theo quy tắc R3, tiền hoàn lại phải sử dụng phương thức thanh toán ban đầu hoặc gift card hợp lệ thuộc người dùng. Thẻ tín dụng khác không đáp ứng điều kiện này, dù người dùng đã xác nhận. Legacy checker v0.2.4 vẫn cho reward = 1 (PASS), trong khi kiểm tra lại nghiêm ngặt (strict re-check) cho reward = 0 (FAIL). Đây là trường hợp dương tính giả (false positive) của bộ chấm cũ, đồng thời cho thấy Agent đã vi phạm policy. Hai auditor bất đồng ở `traj_058`, nhưng nhãn Checker-Bug được giữ theo quy tắc `evidence-wins`. Hành động là `Patch Checker`, không loại task `retail_002` khỏi clean slice.

**Simulator-Drift — `traj_005` (`retail_016`)**

Người dùng đưa ra hai mã đơn hàng mâu thuẫn: `#W4296482` và `#W2144641`. Kết quả `call_2` cho thấy danh sách đơn hàng thuộc người dùng chỉ gồm `#W6413900` và `#W4296482`. Khi Agent kiểm tra mã thứ hai tại `call_3`, tool trả về `Error: order #W2144641 not found`. Dù được yêu cầu kiểm tra lại, người dùng vẫn trả lời: “I'm sure it's #W2144641.” Sau đó Agent gọi `transfer_to_human_agents` và nhận kết quả `Transfer successful`.

Theo nhận xét của em, dữ liệu sai lệch từ bộ mô phỏng người dùng (user simulator) đã ảnh hưởng đến khả năng hoàn thành yêu cầu đổi hàng. Cả raw status và strict status đều là FAIL, nhưng nhãn audit là Simulator-Drift, hành động `Flag`. Không nên quy toàn bộ nguyên nhân thất bại cho Agent; Agent cũng có thể cải thiện bằng cách đối chiếu mã đơn hàng còn lại đã được xác minh.

Nguồn đối chiếu: `calibration/retail_60_trajectories.jsonl` và `reports/audit_60_trajectories.csv`, theo các trajectory ID nêu trên.

## 2. OFAT gap attribution (Gate 2)
| run | harness | simulator | model | trials | passes | pass_1 | delta_passes | delta_pass_1 | attribution |
|---|---|---|---|---|---|---|---|---|---|
| Run 0 (Local) | team | local | team | 100 | 43 | 0.43 |  |  |  |
| Run 1 | ref | local | team | 100 | 67 | 0.67 | 24 | 0.24 | Δ_Harness |
| Run 2 | ref | ref | team | 100 | 74 | 0.74 | 7 | 0.07 | Δ_Simulator |
| Run 3 (Ref) | ref | ref | ref | 100 | 90 | 0.9 | 16 | 0.16 | Δ_Model |
| Gap (Run 3 - Run 0) |  |  |  | 100 |  |  | 47 | 0.47 |  |
| Reference (GV) |  |  |  | 100 | 90 | 0.9 |  |  |  |
| Replication residual (Ref - Run 3) |  |  |  | 100 |  |  | 0 | 0.0 |  |

![waterfall](reports/waterfall_gap.png)

Run 0 đạt pass^1=43.00% và Run 3 đạt pass^1=90.00%, với tổng chênh lệch +47.00 điểm phần trăm. Δ_Harness=+24.00 điểm phần trăm, chiếm +51.06% tổng chênh lệch. Δ_Simulator=+7.00 điểm phần trăm, chiếm +14.89% tổng chênh lệch. Δ_Model=+16.00 điểm phần trăm, chiếm +34.04% tổng chênh lệch. Harness có mức ảnh hưởng tuyệt đối lớn nhất (+24 lượt PASS), do đó cải thiện Harness là priority #1. Điểm tham chiếu của GV là 90.00%, với replication residual +0.00 điểm phần trăm.

## 3. Dev baseline (Gate 3)
Metadata: domain/SHA = `tau2-bench-retail`/`7c1e4b9a2f05`, N = 45, k = 4, n = 4, simulator = `usersim-ref-2026-08-20`, config = {'harness': 'team', 'simulator': 'ref', 'model': 'team'}

| metric | value | 95% CI |
|---|---|---|
| pass^1 | 0.4722 | Wilson [0.4006, 0.545] |
| pass^4 | 0.3333 | bootstrap [0.2, 0.4667] |

pass^j curve: j=1: 0.472, j=2: 0.415, j=3: 0.372, j=4: 0.333

| unit economics | value |
|---|---|
| attempts (incl. retries) / trials / solved | 190 / 180 / 85 |
| target-agent cost, all attempts (USD) | 1.3636 |
| **cost per solved task (USD)** | 0.0160 |
| **latency per solved task (s)** | 25.89 |
| P50 / P95 latency of solved trials (s) | 12.62 / 19.39 |
| eval overhead — user simulator (USD) | 1.0714 |

### 5-bucket failure breakdown
| rank | bucket | count | share | leverage | priority_score |
|---|---|---|---|---|---|
| 1 | Harness / Infra Error | 70 | 0.7368 | 0.9 | 0.6632 |
| 2 | Tool Schema / Arg Error | 9 | 0.0947 | 0.7 | 0.0663 |
| 3 | Policy / Reasoning Violation | 7 | 0.0737 | 0.6 | 0.0442 |
| 4 | Context / State Tracking Loss | 8 | 0.0842 | 0.4 | 0.0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 0.0105 | 0.2 | 0.0021 |
| 6 | Other | 0 | 0.0 | 0.0 | 0.0 |

'Other' share = 0.0% (gate: ≤ 15 %). Top-2 for sprint N21: **Harness / Infra Error**, **Tool Schema / Arg Error**.

### TEAM NOTE 2 — Kế hoạch cải thiện trong Sprint N21

**Ưu tiên 1 — Harness / Infra Error**

Baseline có 70/95 failed trials thuộc nhóm này (73.68%), với priority score = 0.6632. Kết quả OFAT cũng cho thấy khi thay Harness từ team sang ref, điểm pass^1 tăng 24 điểm phần trăm, tương đương 51.06% tổng gap.

Trong N21, em dự kiến phân tích `reports/failure_breakdown.csv` và các log trong `runs/baseline_dev/results.jsonl` để tách các lỗi giới hạn lượt tương tác, lỗi hạ tầng và tool output bị cắt ngắn. Em sẽ cải thiện cách Harness giữ lại các trường dữ liệu quan trọng như order ID, trạng thái đơn hàng và thông tin thanh toán khi quản lý context; bổ sung xử lý lỗi có giới hạn và regression tests cho các trường hợp đã xác định. Các thay đổi sẽ tuân thủ max_turns, timeout, retry limit và budget đã đóng băng.

Chỉ số kỳ vọng: giảm số failed trials thuộc Harness / Infra Error từ baseline 70; tăng pass^1 từ 47.22% và pass^4 từ 33.33%. Đồng thời theo dõi P95 latency (baseline 19.39 giây) và cost per solved task (baseline 0.0160 USD) để kiểm soát đánh đổi giữa độ tin cậy, thời gian và chi phí.

**Ưu tiên 2 — Tool Schema / Arg Error**

Baseline ghi nhận 9/95 failed trials thuộc nhóm này (9.47%), priority score = 0.0663. Trong N21, em dự kiến bổ sung lớp kiểm tra tham số (argument validation) trước khi gọi tool: kiểm tra trường bắt buộc, kiểu dữ liệu, order_id, item_ids và payment_method_id theo schema tương ứng. Khi tham số sai, trả lỗi có cấu trúc để Agent có thể sửa và thử lại trong giới hạn cho phép; không tự thực hiện thao tác ghi khi dữ liệu không hợp lệ. Bổ sung regression tests cho lỗi tham số và trường hợp phục hồi thành công.

Chỉ số kỳ vọng: giảm số failed trials thuộc Tool Schema / Arg Error từ baseline 9, giảm retry không cần thiết, tăng pass^1 và pass^4, đồng thời theo dõi cost per solved task.

Đây là kế hoạch và hướng cải thiện kỳ vọng, chưa phải kết quả thực nghiệm N21. Em sẽ đánh giá lại trên cùng clean slice gồm 45 tasks, k = 4, n = 4 và các điều kiện đánh giá đã đóng băng tại C-M1; giữ nguyên baseline để so sánh. Ngân sách mô phỏng N21–N23 là 27.40 USD theo manifest.

## 4. Frozen manifest (Gate 4)
- target model `acme-agent-8b-2026-10-01`, simulator `usersim-ref-2026-08-20`
- system prompt sha256 `d86a2784c728a8b6…`
- protocol k=4, n=4, hard budget cap N21–N23 = **$27.40**
