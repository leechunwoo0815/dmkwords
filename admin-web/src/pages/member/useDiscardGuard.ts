// 弹窗脏数据挽留（第两百一十一批：从 MemberManage.tsx 抽出）
//
// 参照 WM2 P2-11：表单 touched 或受控快照非空时，关弹窗前先问一句，避免"填一半点取消全丢"。
// 抽成 hook 后 8 个弹窗共用同一实现，文案只有一份。
import { useCallback } from "react";
import { Modal } from "antd";

export function useDiscardGuard() {
  return useCallback((dirty: boolean, doDiscard: () => void) => {
    if (dirty) {
      Modal.confirm({
        title: "有未保存的修改",
        content: "已填写的内容将丢失，确定放弃？",
        okText: "放弃修改",
        okButtonProps: { danger: true },
        cancelText: "继续编辑",
        onOk: doDiscard,
      });
    } else {
      doDiscard();
    }
  }, []);
}
