import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from "remotion";

export type SubtitleWord = {
  text: string;
  start: number;
  end: number;
};

export type SubtitleCue = {
  id: number;
  start: number;
  end: number;
  text: string;
  words: SubtitleWord[];
};

export type SubtitleStyle = "clean_cinema" | "bili_pop" | "glass_pill";

export type DynamicSubtitlesProps = {
  cues: SubtitleCue[];
  style?: SubtitleStyle;
  fontFamily?: string;
  accentColor?: string;
  fontSize?: number;
  bottomPadding?: number;
  durationSec?: number;
  fps?: number;
  width?: number;
  height?: number;
};

export const DynamicSubtitles: React.FC<DynamicSubtitlesProps> = ({
  cues = [],
  style = "clean_cinema",
  fontFamily = "Noto Sans CJK SC",
  accentColor = "#fbbf24",
  fontSize = 52,
  bottomPadding = 86,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  const activeCue = cues.find((c) => t >= c.start && t <= c.end);
  if (!activeCue) {
    return <AbsoluteFill style={{ backgroundColor: "transparent" }} />;
  }

  const cueOpacity = interpolate(
    t,
    [activeCue.start, activeCue.start + 0.08],
    [0.2, 1],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const words =
    activeCue.words && activeCue.words.length > 0
      ? activeCue.words
      : [{ text: activeCue.text, start: activeCue.start, end: activeCue.end }];

  const resolvedFont = `"${fontFamily}", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif`;

  const containerStyle: React.CSSProperties =
    style === "glass_pill"
      ? {
          display: "inline-flex",
          flexWrap: "wrap",
          justifyContent: "center",
          alignItems: "baseline",
          maxWidth: "84%",
          background: "rgba(12, 14, 18, 0.56)",
          border: "1px solid rgba(255, 255, 255, 0.14)",
          padding: "12px 28px",
          borderRadius: 999,
          boxShadow: "0 10px 30px rgba(0, 0, 0, 0.28)",
          opacity: cueOpacity,
        }
      : {
          display: "inline-flex",
          flexWrap: "wrap",
          justifyContent: "center",
          alignItems: "baseline",
          maxWidth: "86%",
          background: "transparent",
          padding: "4px 12px",
          opacity: cueOpacity,
        };

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: "flex-end",
        alignItems: "center",
        paddingBottom: bottomPadding,
        paddingLeft: 72,
        paddingRight: 72,
        fontFamily: resolvedFont,
      }}
    >
      <div style={containerStyle}>
        {words.map((w, idx) => {
          const isActive = t >= w.start - 0.02 && t <= w.end + 0.04;
          const isCinema = style === "clean_cinema";
          const isPop = style === "bili_pop";

          const textShadow = isCinema
            ? "0 2px 6px rgba(0,0,0,0.92), 0 4px 18px rgba(0,0,0,0.65), 0 0 2px rgba(0,0,0,0.95)"
            : isPop
            ? "0 3px 0 #090d16, 0 6px 16px rgba(0,0,0,0.75)"
            : "0 2px 8px rgba(0,0,0,0.5)";

          return (
            <span
              key={idx}
              style={{
                display: "inline-block",
                fontSize,
                fontWeight: isCinema ? (isActive ? 700 : 500) : isActive ? 800 : 700,
                letterSpacing: isCinema ? "0.04em" : "0.02em",
                color: isActive ? accentColor : "#ffffff",
                transform: isPop && isActive ? "scale(1.06)" : "scale(1.0)",
                WebkitTextStroke: isPop ? "1.6px rgba(9, 13, 22, 0.9)" : undefined,
                textShadow,
                lineHeight: 1.32,
                padding: "0 1.5px",
              }}
            >
              {w.text}
            </span>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
