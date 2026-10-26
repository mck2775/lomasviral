import React from "react";
import {
  AbsoluteFill,
  Audio,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type Palabra = { inicio: number; fin: number; texto: string };

export type Bloque = {
  nombre: string;
  inicio: number;
  fin: number;
  kicker: string;
  declaracion: string;
  texto: string;
};

export type VideoProps = {
  duracionSegundos: number;
  bloques: Bloque[];
  palabras: Palabra[];
  hashtags: string[];
  slug: string;
};

// Paleta por bloque: el acento cambia con el corte para que se note el avance.
const TONOS = ["#8b5cf6", "#ec4899", "#06b6d4", "#f59e0b"];

const TIPOGRAFIA = '"Arial Black", "Arial Bold", Impact, sans-serif';

/** Área segura de TikTok: la UI tapa los bordes superior e inferior. */
const SAFE_TOP = 240;
const SAFE_BOTTOM = 420;

/** Fondo: degradado vertical + dos manchas de luz que nunca se quedan quietas. */
const Fondo: React.FC<{ frame: number; acento: string }> = ({ frame, acento }) => {
  const x1 = 50 + Math.sin(frame / 45) * 20;
  const y1 = 30 + Math.cos(frame / 60) * 12;
  const x2 = 50 - Math.sin(frame / 55) * 22;
  const y2 = 68 + Math.sin(frame / 70) * 10;

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(55% 38% at ${x1}% ${y1}%, ${acento}55 0%, transparent 68%),
                     radial-gradient(50% 40% at ${x2}% ${y2}%, ${acento}2e 0%, transparent 62%),
                     linear-gradient(180deg, #120a22 0%, #06060f 50%, #000 100%)`,
      }}
    />
  );
};

/** Kicker: etiqueta pequeña arriba, la única referencia fija de la pantalla. */
const Kicker: React.FC<{ texto: string; frame: number; desde: number; acento: string }> = ({
  texto,
  frame,
  desde,
  acento,
}) => {
  const { fps } = useVideoConfig();
  const entrada = spring({ frame: frame - desde, fps, config: { damping: 16, stiffness: 140 } });
  if (frame < desde || !texto) return null;

  return (
    <AbsoluteFill style={{ alignItems: "center", paddingTop: SAFE_TOP }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 18,
          opacity: entrada,
          transform: `translateY(${(1 - entrada) * -24}px)`,
        }}
      >
        <div style={{ width: 56, height: 5, background: acento, borderRadius: 3 }} />
        <span
          style={{
            fontFamily: TIPOGRAFIA,
            fontSize: 34,
            letterSpacing: 8,
            textTransform: "uppercase",
            color: "#ffffffb8",
          }}
        >
          {texto}
        </span>
        <div style={{ width: 56, height: 5, background: acento, borderRadius: 3 }} />
      </div>
    </AbsoluteFill>
  );
};

/**
 * Declaración: la frase grande del bloque, solo en los momentos clave.
 *
 * Entra con un golpe seco (spring muy rígido) y se queda quieta. No se anima
 * mientras está en pantalla a propósito: el movimiento compite con el
 * subtítulo y cansa a los tres segundos.
 */
const Declaracion: React.FC<{
  texto: string;
  frame: number;
  desde: number;
  hasta: number;
  acento: string;
}> = ({ texto, frame, desde, hasta, acento }) => {
  const { fps } = useVideoConfig();
  const entrada = spring({ frame: frame - desde, fps, config: { damping: 12, stiffness: 200 } });
  const salida = interpolate(frame, [hasta - 10, hasta], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  if (frame < desde || frame > hasta || !texto) return null;
  const opacidad = Math.min(entrada, salida);

  return (
    <AbsoluteFill
      style={{
        justifyContent: "center",
        alignItems: "center",
        padding: "0 80px",
        opacity: opacidad,
        transform: `scale(${0.86 + entrada * 0.14})`,
      }}
    >
      <div
        style={{
          fontFamily: TIPOGRAFIA,
          fontSize: 118,
          lineHeight: 0.98,
          color: "#fff",
          textAlign: "center",
          textTransform: "uppercase",
          letterSpacing: -2,
          WebkitTextStroke: "2px rgba(0,0,0,0.4)",
          textShadow: `0 0 60px ${acento}cc, 0 10px 30px rgba(0,0,0,0.9)`,
        }}
      >
        {texto}
      </div>
    </AbsoluteFill>
  );
};

/**
 * Subtítulos karaoke: la palabra que suena va en amarillo y algo más grande.
 *
 * Se muestran pocas palabras a la vez (máximo dos renglones). Un párrafo
 * completo en pantalla obliga a leer en vez de escuchar, y en vertical el
 * ojo no alcanza a barrer esa anchura.
 */
const Subtitulos: React.FC<{ palabras: Palabra[]; frame: number; fps: number }> = ({
  palabras,
  frame,
  fps,
}) => {
  const t = frame / fps;
  const activa = palabras.findIndex((p) => t >= p.inicio && t < p.fin);
  const indice = activa === -1 ? palabras.findIndex((p) => p.inicio > t) : activa;
  if (indice === -1) return null;

  const desde = Math.max(0, indice - 2);
  const ventana = palabras.slice(desde, desde + 5);

  return (
    <AbsoluteFill
      style={{
        justifyContent: "flex-end",
        alignItems: "center",
        paddingBottom: SAFE_BOTTOM,
        paddingLeft: 60,
        paddingRight: 60,
      }}
    >
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "center",
          gap: "4px 16px",
          maxWidth: 960,
        }}
      >
        {ventana.map((p, i) => {
          const idx = desde + i;
          const esActiva = idx === indice;
          const pasada = idx < indice;
          return (
            <span
              key={`${idx}-${p.texto}`}
              style={{
                fontFamily: TIPOGRAFIA,
                fontSize: esActiva ? 84 : 72,
                lineHeight: 1.1,
                textTransform: "uppercase",
                color: esActiva ? "#ffe600" : pasada ? "#ffffff" : "#ffffff7a",
                WebkitTextStroke: "2px rgba(0,0,0,0.55)",
                textShadow: "0 6px 20px rgba(0,0,0,0.95)",
              }}
            >
              {p.texto}
            </span>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

/**
 * Pulso central para los bloques sin declaración.
 *
 * Sin esto el tercio medio queda negro y la vista se cae al subtítulo antes
 * de que el audio lo alcance. No lleva texto: solo da movimiento al encuadre.
 */
const Pulso: React.FC<{ frame: number; acento: string }> = ({ frame, acento }) => {
  const latido = (Math.sin(frame / 22) + 1) / 2;
  const escala = 0.9 + latido * 0.12;

  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
      <div
        style={{
          width: 320,
          height: 320,
          borderRadius: "50%",
          border: `2px solid ${acento}`,
          opacity: 0.1 + latido * 0.18,
          transform: `scale(${escala})`,
          boxShadow: `0 0 120px ${acento}55, inset 0 0 80px ${acento}22`,
        }}
      />
    </AbsoluteFill>
  );
};

/** Barra de progreso: señal de que falta poco, sostiene hasta el final. */
const Barra: React.FC<{ progreso: number; acento: string }> = ({ progreso, acento }) => (
  <AbsoluteFill>
    <div style={{ height: 8, background: "#ffffff14", width: "100%" }}>
      <div
        style={{
          height: "100%",
          width: `${progreso * 100}%`,
          background: acento,
          boxShadow: `0 0 20px ${acento}`,
        }}
      />
    </div>
  </AbsoluteFill>
);

export const VideoTikTok: React.FC<VideoProps> = ({ bloques, palabras }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const t = frame / fps;

  const encontrado = bloques.findIndex((b) => t >= b.inicio && t < b.fin);
  const indice = encontrado === -1 ? bloques.length - 1 : encontrado;
  const bloque = bloques[indice];
  const acento = TONOS[indice % TONOS.length];

  return (
    <AbsoluteFill style={{ backgroundColor: "#000" }}>
      <Fondo frame={frame} acento={acento} />

      <Kicker
        texto={bloque.kicker}
        frame={frame}
        desde={Math.round(bloque.inicio * fps)}
        acento={acento}
      />

      {!bloque.declaracion && <Pulso frame={frame} acento={acento} />}

      <Declaracion
        texto={bloque.declaracion}
        frame={frame}
        desde={Math.round(bloque.inicio * fps)}
        hasta={Math.round(bloque.fin * fps)}
        acento={acento}
      />

      <Subtitulos palabras={palabras} frame={frame} fps={fps} />

      <Barra progreso={frame / durationInFrames} acento={acento} />

      {/* La voz va aquí: sin Audio el render sale mudo y TikTok lo rechaza. */}
      <Audio src={staticFile("tts.mp3")} />
    </AbsoluteFill>
  );
};
