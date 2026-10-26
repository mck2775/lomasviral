import { Config } from "@remotion/cli/config";

// El video se sube tal cual a TikTok: H.264 + yuv420p es lo que acepta el
// endpoint de publicación sin recodificar.
Config.setVideoImageFormat("jpeg");
Config.setPixelFormat("yuv420p");
Config.setCodec("h264");
Config.setCrf(18);
Config.setOverwriteOutput(true);
