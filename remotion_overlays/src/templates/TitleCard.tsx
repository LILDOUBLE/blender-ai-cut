import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type TitleCardProps = {
  title: string;
  subtitle?: string;
  accentColor?: string;
  fontFamily?: string;
  durationSec?: number;
  fps?: number;
  width?: number;
  height?: number;
};

export const TitleCard: React.FC<TitleCardProps> = ({
  title,
  subtitle = "",
  accentColor = "#fbbf24",
  fontFamily = "Noto Sans CJK SC",
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const enter = spring({
    frame,
    fps,
    config: { damping: 20, stiffness: 140, mass: 0.8 },
  });

  const exitStart = Math.max(10, durationInFrames - Math.round(fps * 0.4));
  const exit = interpolate(frame, [exitStart, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const opacity = Math.min(enter, exit);
  const translateY = interpolate(enter, [0, 1], [28, 0]);
  const lineWidth = interpolate(enter, [0, 1], [0, 72]);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: "center",
        alignItems: "center",
        fontFamily: `"${fontFamily}", "Noto Sans CJK SC", sans-serif`,
      }}
    >
      <div
        style={{
          opacity,
          transform: `translateY(${translateY}px)`,
          textAlign: "center",
          maxWidth: "78%",
          padding: "36px 56px",
          borderRadius: 20,
          background:
            "linear-gradient(180deg, rgba(14,16,22,0.72) 0%, rgba(10,12,16,0.82) 100%)",
          border: "1px solid rgba(255, 255, 255, 0.12)",
          boxShadow: "0 24px 64px rgba(0, 0, 0, 0.42)",
        }}
      >
        <div
          style={{
            width: lineWidth,
            height: 4,
            borderRadius: 2,
            background: accentColor,
            margin: "0 auto 22px auto",
          }}
        />
        <div
          style={{
            fontSize: 64,
            fontWeight: 700,
            color: "#ffffff",
            lineHeight: 1.24,
            letterSpacing: "0.04em",
            textShadow: "0 4px 20px rgba(0,0,0,0.45)",
          }}
        >
          {title}
        </div>
        {subtitle ? (
          <div
            style={{
              marginTop: 14,
              fontSize: 30,
              fontWeight: 400,
              color: "rgba(241, 245, 249, 0.82)",
              lineHeight: 1.4,
              letterSpacing: "0.03em",
            }}
          >
            {subtitle}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
