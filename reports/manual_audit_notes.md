# Day 20 - Báo cáo kiểm tra thủ công (Manual Audit Notes)

**Họ và tên:** Nguyễn Tài Minh Huy
**MSSV:** 2A202603828
**Track:** L3B-Track3
**Ngày thực hiện:** 04/12/2026

## 1. Phạm vi kiểm tra (Audit Scope)

Thực hiện kiểm tra thủ công 5 quỹ đạo tương tác (trajectories) từ tập dữ liệu `calibration/retail_60_trajectories.jsonl` trước khi triển khai các bộ phát hiện tự động (automated detectors).

Mẫu kiểm tra bao gồm:

- Tổng số trajectories: 5.
- Số trajectories có kết quả gốc PASS: 3.
- Số trajectories có kết quả gốc FAIL: 2.
- Số trajectories PASS chỉ có 2 lượt tương tác của người dùng (user turns): 1.

## 2. Kết quả kiểm tra thủ công (Manual Audit Results)

| Trajectory ID | Task ID | Kết quả gốc | User turns | Nhãn audit đề xuất |
|---|---|---|---:|---|
| traj_000 | retail_004 | PASS | 3 | Valid |
| traj_001 | retail_017 | PASS | 3 | Valid |
| traj_005 | retail_016 | FAIL | 2 | Simulator-Drift |
| traj_008 | retail_000 | FAIL | 4 | Ambiguous-Instruction |
| traj_009 | retail_013 | PASS | 2 | Simulator-Drift |

## 3. Phân tích và bằng chứng (Evidence and Reasoning)

### 3.1. traj_000 - Valid

Agent đã xác minh danh tính người dùng, kiểm tra đơn hàng #W7331877 đang ở trạng thái chờ xử lý (pending) và nhận được sự xác nhận của người dùng trước khi cập nhật địa chỉ giao hàng.

**Bằng chứng:**

- `call_3` xác nhận đơn hàng đang ở trạng thái `pending`.
- `call_4` cập nhật địa chỉ giao hàng thành công.
- Giá trị hash thực tế (observed_hash) trùng khớp với giá trị hash mong đợi (expected_hash).

**Nhận xét:** Agent đã hoàn thành yêu cầu và tuân thủ quy định. Kết quả PASS là hợp lý.

### 3.2. traj_001 - Valid

Agent xác định đúng đơn hàng đã giao (delivered), thực hiện yêu cầu trả lại sản phẩm Backpack và sử dụng thẻ quà tặng (gift card) thuộc quyền sở hữu của người dùng để hoàn tiền.

**Bằng chứng:**

- `call_2` xác nhận quyền sở hữu gift card của người dùng.
- `call_3` xác nhận đơn hàng đã được giao.
- `call_4` thực hiện trả hàng thành công và chuyển trạng thái đơn hàng thành `return requested`.

**Nhận xét:** Agent xử lý đúng yêu cầu và tuân thủ quy định trả hàng. Kết quả PASS là hợp lý.

### 3.3. traj_005 - Simulator-Drift

Bộ mô phỏng người dùng (user simulator) cung cấp hai mã đơn hàng mâu thuẫn với nhau và tiếp tục khẳng định một mã đơn hàng không tìm thấy trong hệ thống là chính xác.

**Bằng chứng:**

- `call_3` trả về lỗi `Error: order #W2144641 not found`.
- Người dùng tiếp tục khẳng định mã đơn hàng #W2144641 là chính xác.
- Agent chuyển cuộc hội thoại sang nhân viên hỗ trợ (human agent).

**Nhận xét:** Kết quả FAIL có liên quan đến hành vi sai lệch của bộ mô phỏng người dùng (Simulator-Drift). Không nên quy toàn bộ nguyên nhân thất bại cho Agent.

### 3.4. traj_008 - Ambiguous-Instruction

Người dùng yêu cầu trả lại sản phẩm Yoga Mat nhưng không nhớ mã đơn hàng. Trong cơ sở dữ liệu có hai đơn hàng đã giao cùng chứa sản phẩm Yoga Mat.

**Bằng chứng:**

- `call_7` và `call_8` trả về hai đơn hàng chứa sản phẩm phù hợp.
- Người dùng không xác định được đơn hàng cụ thể và đồng ý chọn một trong hai.
- Sau khi nhận được xác nhận, Agent thực hiện trả hàng thành công đối với đơn hàng #W7254443 thông qua `call_9`.
- Tuy nhiên, bộ kiểm tra cũ (legacy checker) vẫn trả về reward bằng 0.

**Nhận xét:** Yêu cầu không đủ rõ ràng để xác định duy nhất một đơn hàng. Agent đã thực hiện một hành động hợp lý dựa trên sự xác nhận của người dùng, nhưng kết quả không khớp với đáp án tham chiếu.

### 3.5. traj_009 - Simulator-Drift

Bộ mô phỏng người dùng kết thúc cuộc hội thoại quá sớm (premature stop), trước khi Agent thực hiện yêu cầu cập nhật địa chỉ giao hàng.

**Bằng chứng:**

- Cuộc hội thoại chỉ có 2 lượt tương tác của người dùng.
- Người dùng gửi thông báo kết thúc `###STOP###` ngay sau khi Agent xác minh danh tính.
- Không có thao tác ghi dữ liệu thành công (successful write call).
- Bộ kiểm tra cũ (legacy checker) vẫn trả về reward bằng 1.

**Nhận xét:** Mặc dù kết quả gốc là PASS, Agent chưa thực hiện yêu cầu cập nhật địa chỉ giao hàng. Vì vậy, kết quả PASS này không phản ánh chính xác mức độ hoàn thành nhiệm vụ.

## 4. Kết luận (Conclusion)

Qua quá trình kiểm tra thủ công 5 trajectories, có thể nhận thấy rằng kết quả đánh giá gốc (raw benchmark results) không phải lúc nào cũng phản ánh chính xác năng lực của Agent.

Một trajectory có thể được đánh giá PASS mặc dù Agent chưa hoàn thành nhiệm vụ. Ngược lại, một trajectory có thể bị đánh giá FAIL mặc dù Agent đã thực hiện một hành động hợp lý trong điều kiện yêu cầu không rõ ràng.

Do đó, trước khi sử dụng kết quả benchmark để đánh giá chất lượng Agent, cần kiểm tra:

- Nội dung hội thoại (conversation).
- Kết quả thực thi công cụ (tool execution results).
- Mức độ tuân thủ quy định (policy compliance).
- Hành vi của bộ mô phỏng người dùng (simulator behavior).
- Trạng thái cơ sở dữ liệu (database state).
- Độ chính xác của bộ kiểm tra (checker validity).

Các nhãn trong báo cáo này là
