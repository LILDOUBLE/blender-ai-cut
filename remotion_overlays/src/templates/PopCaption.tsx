import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type PopCaptionProps = {
  title: string;
  subtitle?: string;
  accentColor?: string;
  durationSec?: number;
  fps?: number;
  width?: number;
  height?: number;
};

export const PopCaption: React.FC<PopCaptionProps> = ({
  title,
  subtitle = "",
  accentColor = "#facc15",
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const pop = spring({
    frame,
    fps,
    config: { damping: 10, stiffness: 220, mass: 0.5 },
  });

  const exitStart = Math.max(8, durationInFrames - Math.round(fps * 0.25));
  const exit = interpolate(frame, [exitStart, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const scale = interpolate(pop, [0, 1], [0.65, 1]);
  const opacity = Math.min(pop, exit);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: "flex-end",
        alignItems: "center",
        paddingBottom: 130,
        fontFamily:
          '"Noto Sans CJK SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif',
      }}
    >
      <div
        style={{
          opacity,
          transform: `scale(${scale})`,
          textAlign: "center",
          maxWidth: "84%",
        }}
      >
        <div
          style={{
            display: "inline-block",
            fontSize: 72,
            fontWeight: 900,
            color: accentColor,
            lineHeight: 1.2,
            WebkitTextStroke: "3px #0f172a",
            textShadow: "0 10px 28px rgba(0, 0, 0, 0.75)",
          }}
        >
          {title}
        </div>
        {subtitle ? (
          <div
            style={{
              marginTop: 12,
              display: "inline-block",
              background: "rgba(15, 23, 42, 0.85)",
              color: "#f8fafc",
              fontSize: 32,
              fontWeight: 600,
              padding: "8px 24px",
              borderRadius: 12,
            }}
          >
            {subtitle}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
