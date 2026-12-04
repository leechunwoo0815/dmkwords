// 封面与音频卡片（第两百一十四批：从 BookDetail.tsx 抽出）
//
// 上传进度与转码提示都在这里：封面上传后统一转 JPG；音频上传后服务端转 64kbps 单声道 MP3，
// 进度到 100% 后进度条文案显示「转码中…」（服务端还在转码）。
import { App as AntdApp, Button, Card, Progress, Space, Tag, Typography, Upload } from "antd";
import { useState } from "react";

import { apiMediaUrl, apiUploadAudio, apiUploadCover, type Book } from "../../api/catalog";
import PreviewImage from "../../components/PreviewImage";

export function MediaCard({
  book,
  bookId,
  reload,
}: {
  book: Book;
  bookId: number;
  /** 上传成功后全量刷新（missing 等派生字段以后端最新计算为准） */
  reload: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [coverProgress, setCoverProgress] = useState<number | null>(null);
  const [audioProgress, setAudioProgress] = useState<number | null>(null);

  return (
    <Card title="封面与音频" size="small" style={{ marginBottom: 16 }}>
      <Space size="large" wrap>
        <div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            封面
          </Typography.Text>
          <div style={{ margin: "4px 0 8px" }}>
            <PreviewImage
              src={book.cover_path ? apiMediaUrl(bookId, "cover", book.cover_path ?? undefined) : null}
              alt="封面"
              width={72}
              height={100}
              emptyText="未上传"
            />
          </div>
          <Upload
            accept=".jpg,.jpeg,.png,.webp"
            maxCount={1}
            showUploadList={false}
            disabled={coverProgress !== null}
            customRequest={async ({ file, onSuccess, onError }) => {
              setCoverProgress(0);
              try {
                await apiUploadCover(bookId, file as File, (p) => setCoverProgress(p));
                reload();
                message.success("封面上传成功（已统一转 JPG）");
                setCoverProgress(null);
                onSuccess?.(null);
              } catch (e) {
                message.error(e instanceof Error ? e.message : "上传失败");
                setCoverProgress(null);
                onError?.(e as Error);
              }
            }}
          >
            <Button size="small" loading={coverProgress !== null}>
              上传封面
            </Button>
          </Upload>
          {coverProgress !== null && (
            <Progress percent={coverProgress} size="small" status="active" style={{ width: 160, marginTop: 6 }} />
          )}
        </div>
        <div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            配套音频（MP3/M4A/WAV/FLAC/OGG，上传后自动转为 64kbps 单声道 MP3）
          </Typography.Text>
          <div style={{ margin: "4px 0 8px" }}>
            {book.audio_path ? (
              <Space>
                <Tag color="green">已上传</Tag>
                {book.audio_duration_seconds ? (
                  <Typography.Text type="secondary">
                    约 {Math.ceil(book.audio_duration_seconds / 60)} 分钟
                  </Typography.Text>
                ) : null}
                <audio
                  controls
                  preload="metadata"
                  style={{ width: 320, height: 36 }}
                  src={apiMediaUrl(bookId, "audio", book.audio_path ?? undefined)}
                />
              </Space>
            ) : (
              <Tag>未上传</Tag>
            )}
          </div>
          <Upload
            accept=".mp3,.m4a,.aac,.wav,.flac,.ogg,.opus,.wma"
            maxCount={1}
            showUploadList={false}
            disabled={audioProgress !== null}
            customRequest={async ({ file, onSuccess, onError }) => {
              setAudioProgress(0);
              try {
                await apiUploadAudio(bookId, file as File, (p) => setAudioProgress(p));
                reload();
                message.success("音频上传成功");
                setAudioProgress(null);
                onSuccess?.(null);
              } catch (e) {
                message.error(e instanceof Error ? e.message : "上传失败");
                setAudioProgress(null);
                onError?.(e as Error);
              }
            }}
          >
            <Button size="small" loading={audioProgress !== null}>
              上传音频
            </Button>
          </Upload>
          {audioProgress !== null && (
            <Progress
              percent={audioProgress}
              size="small"
              status="active"
              format={(p) => (p !== undefined && p < 100 ? `${p}%` : "转码中…")}
              style={{ width: 320, marginTop: 6 }}
            />
          )}
        </div>
      </Space>
    </Card>
  );
}
