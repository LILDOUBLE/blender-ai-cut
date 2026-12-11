import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type LowerThirdProps = {
  title: string;
  subtitle?: string;
  accentColor?: string;
  durationSec?: number;
  fps?: number;
  width?: number;
  height?: number;
};

export const LowerThird: React.FC<LowerThirdProps> = ({
  title,
  subtitle = "",
  accentColor = "#f59e0b",
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const enter = spring({
    frame,
    fps,
    config: { damping: 16, stiffness: 180, mass: 0.6 },
  });

  const exitStart = Math.max(10, durationInFrames - Math.round(fps * 0.4));
  const exit = interpolate(frame, [exitStart, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const translateX = interpolate(enter, [0, 1], [-120, 0]);
  const opacity = Math.min(enter, exit);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: "flex-end",
        alignItems: "flex-start",
        padding: "0 0 96px 88px",
        fontFamily:
          '"Noto Sans CJK SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif',
      }}
    >
      <div
        style={{
          opacity,
          transform: `translateX(${translateX}px)`,
          display: "flex",
          alignItems: "center",
          gap: 20,
          background: "rgba(15, 23, 42, 0.88)",
          borderRadius: 16,
          padding: "20px 34px 20px 24px",
          borderLeft: `10px solid ${accentColor}`,
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.4)",
        }}
      >
        <div>
          <div
            style={{
              fontSize: 44,
              fontWeight: 800,
              color: "#ffffff",
              lineHeight: 1.2,
            }}
          >
            {title}
          </div>
          {subtitle ? (
            <div
              style={{
                marginTop: 6,
                fontSize: 26,
                fontWeight: 500,
                color: "#cbd5e1",
                lineHeight: 1.3,
              }}
            >
              {subtitle}
            </div>
          ) : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};
