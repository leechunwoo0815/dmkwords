// admin-web/src/pages/monitor/ServerMonitorRangeBar.tsx — 区间工具条（2026-12-02 从 Trends 拆出）
//
// 为什么拆：加「自定义窗口 + 暂停 + 导出」后 Trends 涨到 412 行，触 `test_b5_3_size_guard` 的 400 行红线
// （与 B5-3 单页拆分同一纪律）。工具条与图表本来就是两件事：它只管"看哪段、要不要刷新、要不要导出"。
import { DownloadOutlined, PauseCircleOutlined, PlayCircleOutlined, WarningOutlined } from "@ant-design/icons";
import { Button, Segmented, Slider, Tooltip } from "antd";

import {
  CUSTOM_MAX_MINUTES,
  CUSTOM_MIN_MINUTES,
  CUSTOM_STEP_MINUTES,
  formatWindow,
  RANGES,
  type RangeKey,
} from "./range";

export type RangeBarProps = {
  range: RangeKey;
  onRangeChange: (next: RangeKey) => void;
  customMinutes: number;
  onCustomMinutesChange: (next: number) => void;
  windowMinutes: number;
  paused: boolean;
  onTogglePause: () => void;
  onExport: () => void;
  /** 当前视图是否有数据（决定「导出 CSV」可点） */
  canExport: boolean;
  isLiveRange: boolean;
  historyLoading: boolean;
  historyEmpty: boolean;
  pointsCount: number;
  coverageShort: boolean;
  spanMinutes: number;
  usingFallback: boolean;
  sampleStale: boolean;
  lastSampleAgeMin: number;
  stepLabel: string;
};

export function ServerMonitorRangeBar(props: RangeBarProps) {
  const {
    range,
    onRangeChange,
    customMinutes,
    onCustomMinutesChange,
    windowMinutes,
    paused,
    onTogglePause,
    onExport,
    canExport,
    isLiveRange,
    historyLoading,
    historyEmpty,
    pointsCount,
    coverageShort,
    spanMinutes,
    usingFallback,
    sampleStale,
    lastSampleAgeMin,
    stepLabel,
  } = props;

  return (
    <div className="sm-range-bar">
        <Segmented
          value={range}
          onChange={(v) => onRangeChange(v as RangeKey)}
          options={RANGES.map((r) => ({ value: r.key, label: r.label }))}
        />
        <div className="sm-range-actions">
          {/* 自定义窗口：5 分钟–24 小时自由拖（运维排查时不必被预设卡住） */}
          {range === "custom" && (
            <span className="sm-range-custom">
              <Slider
                min={CUSTOM_MIN_MINUTES}
                max={CUSTOM_MAX_MINUTES}
                step={CUSTOM_STEP_MINUTES}
                value={customMinutes}
                onChange={(v) => onCustomMinutesChange(v as number)}
                tooltip={{ formatter: (v) => formatWindow(Number(v ?? 0)) }}
                style={{ width: 168, margin: 0 }}
              />
              <span className="sm-range-custom-label">近 {formatWindow(customMinutes)}</span>
            </span>
          )}
          <Tooltip title={paused ? "恢复自动刷新" : "暂停自动刷新（排查尖峰时曲线不再滚动）"}>
            <Button
              size="small"
              type={paused ? "primary" : "default"}
              icon={paused ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
              onClick={onTogglePause}
            >
              {paused ? "已暂停" : "暂停刷新"}
            </Button>
          </Tooltip>
          <Tooltip title={`导出「近 ${formatWindow(windowMinutes)}」全部采样点（CSV，含 CPU/内存/负载/网络/磁盘/请求/P95）`}>
            <Button size="small" icon={<DownloadOutlined />} onClick={onExport} disabled={!canExport}>
              导出 CSV
            </Button>
          </Tooltip>
        </div>
        <div className="sm-range-meta">
          {isLiveRange
            ? "已回填最近 10 分钟（服务端 60 秒采样）· 之后每 10 秒追加实时点"
            : historyLoading && historyEmpty
              ? "正在读取历史采样…"
              : `窗口 ${formatWindow(windowMinutes)} · 服务端采样 · ${stepLabel}粒度 · 共 ${pointsCount} 个点${
                  coverageShort ? ` · 当前仅覆盖 ${spanMinutes} 分钟` : ""
                }`}
          {usingFallback ? " · 历史为空，暂显示本次页面数据" : ""}
          {sampleStale && (
            <span className="sm-range-stale">
              <WarningOutlined /> 最近采样 {lastSampleAgeMin.toFixed(0)} 分钟前，采样可能已停止
            </span>
          )}
        </div>
      </div>
  );
}
