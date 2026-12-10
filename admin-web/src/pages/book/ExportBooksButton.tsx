// admin-web/src/pages/book/ExportBooksButton.tsx — 图书列表导出（批 272）
import { App as AntdApp, Button } from "antd";
import { useState } from "react";

import { apiExportBooks } from "../../api/catalog";

type Params = Parameters<typeof apiExportBooks>[0];

export function ExportBooksButton({ params }: { params: Params }) {
  const { message } = AntdApp.useApp();
  const [exporting, setExporting] = useState(false);
  return (
    <Button
      loading={exporting}
      onClick={async () => {
        setExporting(true);
        try {
          await apiExportBooks(params);
          message.success("已导出当前筛选结果");
        } catch (e) {
          message.error(e instanceof Error ? e.message : "导出失败");
        } finally {
          setExporting(false);
        }
      }}
    >
      导出 Excel
    </Button>
  );
}
