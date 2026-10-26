import React from "react";
import { Composition } from "remotion";
import { VideoTikTok, type VideoProps } from "./VideoTikTok";
import guion from "../data/video.json";

const FPS = 30;

export const RemotionRoot: React.FC = () => {
  const props = guion as VideoProps;
  const duracion = Math.ceil(props.duracionSegundos * FPS);

  return (
    <Composition
      id="VideoTikTok"
      component={VideoTikTok}
      durationInFrames={duracion}
      fps={FPS}
      width={1080}
      height={1920}
      defaultProps={props}
    />
  );
};
