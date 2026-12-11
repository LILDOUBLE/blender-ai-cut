import React from "react";
import { Composition } from "remotion";
import { TitleCard, TitleCardProps } from "./templates/TitleCard";
import { LowerThird, LowerThirdProps } from "./templates/LowerThird";
import { PopCaption, PopCaptionProps } from "./templates/PopCaption";
import {
  DynamicSubtitles,
  DynamicSubtitlesProps,
} from "./templates/DynamicSubtitles";

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition<TitleCardProps>
        id="TitleCard"
        component={TitleCard}
        durationInFrames={90}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={{
          title: "核心观点标题",
          subtitle: "这里是补充说明副标题",
          accentColor: "#38bdf8",
          durationSec: 3,
        }}
        calculateMetadata={({ props }) => {
          const fps = props.fps ?? 30;
          const durationSec = props.durationSec ?? 3;
          return {
            fps,
            durationInFrames: Math.max(15, Math.round(durationSec * fps)),
            width: props.width ?? 1920,
            height: props.height ?? 1080,
          };
        }}
      />
      <Composition<LowerThirdProps>
        id="LowerThird"
        component={LowerThird}
        durationInFrames={90}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={{
          title: "Blender 5.0 VSE",
          subtitle: "开源 AI 剪辑工作台",
          accentColor: "#f59e0b",
          durationSec: 3,
        }}
        calculateMetadata={({ props }) => {
          const fps = props.fps ?? 30;
          const durationSec = props.durationSec ?? 3;
          return {
            fps,
            durationInFrames: Math.max(15, Math.round(durationSec * fps)),
            width: props.width ?? 1920,
            height: props.height ?? 1080,
          };
        }}
      />
      <Composition<PopCaptionProps>
        id="PopCaption"
        component={PopCaption}
        durationInFrames={60}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={{
          title: "高能重点金句！",
          subtitle: "",
          accentColor: "#facc15",
          durationSec: 2,
        }}
        calculateMetadata={({ props }) => {
          const fps = props.fps ?? 30;
          const durationSec = props.durationSec ?? 2;
          return {
            fps,
            durationInFrames: Math.max(15, Math.round(durationSec * fps)),
            width: props.width ?? 1920,
            height: props.height ?? 1080,
          };
        }}
      />
      <Composition<DynamicSubtitlesProps>
        id="DynamicSubtitles"
        component={DynamicSubtitles}
        durationInFrames={300}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={{
          cues: [],
          style: "clean_cinema",
          fontFamily: "Noto Sans CJK SC",
          accentColor: "#fbbf24",
          fontSize: 52,
          bottomPadding: 86,
          durationSec: 10,
        }}
        calculateMetadata={({ props }) => {
          const fps = props.fps ?? 30;
          const durationSec = props.durationSec ?? 10;
          return {
            fps,
            durationInFrames: Math.max(15, Math.ceil(durationSec * fps)),
            width: props.width ?? 1920,
            height: props.height ?? 1080,
          };
        }}
      />
    </>
  );
};
