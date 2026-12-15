// 孩子档案的"收纳/恢复"两个弹窗（批 281）— 从 MemberManage 抽出（该页贴 800 行红线）
//
// 归档（列表收纳）与恢复（撤销软删）语义不同，各自一个弹窗；父页只传"当前目标"与回调。
import type { Child } from "../../api/members";
import ArchiveChildModal from "./ArchiveChildModal";
import RestoreChildModal from "./RestoreChildModal";

export default function ChildLifecycleModals({
  archiveTarget,
  restoreTarget,
  onCloseArchive,
  onCloseRestore,
  onDone,
}: {
  archiveTarget: { child: Child; archived: boolean } | null;
  restoreTarget: Child | null;
  onCloseArchive: () => void;
  onCloseRestore: () => void;
  onDone: () => void;
}) {
  return (
    <>
      <ArchiveChildModal target={archiveTarget} onClose={onCloseArchive} onDone={onDone} />
      <RestoreChildModal target={restoreTarget} onClose={onCloseRestore} onDone={onDone} />
    </>
  );
}
