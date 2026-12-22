import React, { useEffect, useRef } from 'react';

interface CinematicWebGLCanvasProps {
  reducedMotion: boolean;
  onUnsupported?: () => void;
}

/**
 * Lightweight, zero-dependency WebGL geometric particle & wireframe backdrop.
 * Lazy-loaded only in dark mode when reduced-motion is inactive; degrades gracefully if WebGL is unavailable.
 */
export const CinematicWebGLCanvas: React.FC<CinematicWebGLCanvasProps> = ({
  reducedMotion,
  onUnsupported,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    let gl: WebGLRenderingContext | null = null;
    try {
      gl = (canvas.getContext('webgl', { alpha: true, antialias: true, powerPreference: 'low-power' }) ||
        canvas.getContext('experimental-webgl', { alpha: true })) as WebGLRenderingContext | null;
    } catch {
      gl = null;
    }

    if (!gl) {
      onUnsupported?.();
      return;
    }

    const vsSource = `
      attribute vec3 aPos;
      attribute vec3 aColor;
      uniform float uTime;
      uniform vec2 uAspect;
      uniform vec2 uParallax;
      varying vec3 vColor;
      void main() {
        float ca = cos(uTime * 0.14);
        float sa = sin(uTime * 0.14);
        float cb = cos(uTime * 0.09);
        float sb = sin(uTime * 0.09);
        vec3 p = aPos;
        p.xz = mat2(ca, -sa, sa, ca) * p.xz;
        p.yz = mat2(cb, -sb, sb, cb) * p.yz;
        p.x += uParallax.x * 0.12;
        p.y += uParallax.y * 0.08;
        float z = p.z + 2.6;
        gl_Position = vec4((p.x / z) * uAspect.x, (p.y / z) * uAspect.y, 0.0, 1.0);
        gl_PointSize = clamp(5.5 / z, 1.8, 4.2);
        vColor = aColor;
      }
    `;
    const fsSource = `
      precision mediump float;
      varying vec3 vColor;
      void main() {
        vec2 c = gl_PointCoord - vec2(0.5);
        if (dot(c, c) > 0.25) discard;
        gl_FragColor = vec4(vColor, 0.42);
      }
    `;

    const compile = (type: number, src: string) => {
      const sh = gl!.createShader(type);
      if (!sh) return null;
      gl!.shaderSource(sh, src);
      gl!.compileShader(sh);
      if (!gl!.getShaderParameter(sh, gl!.COMPILE_STATUS)) {
        gl!.deleteShader(sh);
        return null;
      }
      return sh;
    };

    const vs = compile(gl.VERTEX_SHADER, vsSource);
    const fs = compile(gl.FRAGMENT_SHADER, fsSource);
    const prog = gl.createProgram();
    if (!vs || !fs || !prog) {
      onUnsupported?.();
      return;
    }
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      onUnsupported?.();
      return;
    }

    const isMobile = typeof window !== 'undefined' && window.innerWidth < 768;
    const count = isMobile ? 42 : 84;
    const data = new Float32Array(count * 6);
    for (let i = 0; i < count; i++) {
      const phi = Math.acos(1 - (2 * (i + 0.5)) / count);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const radius = 1.15 + (i % 5) * 0.22;
      data[i * 6] = radius * Math.sin(phi) * Math.cos(theta);
      data[i * 6 + 1] = radius * Math.sin(phi) * Math.sin(theta) * 0.72;
      data[i * 6 + 2] = radius * Math.cos(phi);
      const isCyan = i % 2 === 0;
      data[i * 6 + 3] = isCyan ? 0.086 : 0.063;
      data[i * 6 + 4] = isCyan ? 0.851 : 0.725;
      data[i * 6 + 5] = isCyan ? 0.961 : 0.506;
    }

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);

    const aPos = gl.getAttribLocation(prog, 'aPos');
    const aColor = gl.getAttribLocation(prog, 'aColor');
    const uTime = gl.getUniformLocation(prog, 'uTime');
    const uAspect = gl.getUniformLocation(prog, 'uAspect');
    const uParallax = gl.getUniformLocation(prog, 'uParallax');

    gl.useProgram(prog);
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 24, 0);
    gl.enableVertexAttribArray(aColor);
    gl.vertexAttribPointer(aColor, 3, gl.FLOAT, false, 24, 12);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);

    let px = 0;
    let py = 0;
    const onPointerMove = (e: PointerEvent) => {
      if (reducedMotion) return;
      px = (e.clientX / Math.max(window.innerWidth, 1) - 0.5) * 1.4;
      py = (e.clientY / Math.max(window.innerHeight, 1) - 0.5) * -0.9;
    };

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      const w = Math.max(1, Math.floor(window.innerWidth * dpr));
      const h = Math.max(1, Math.floor(window.innerHeight * dpr));
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      gl!.viewport(0, 0, w, h);
      const aspect = w / h;
      gl!.uniform2f(uAspect, aspect > 1 ? 1 / aspect : 1, aspect > 1 ? 1 : aspect);
    };
    resize();

    let animId: number | null = null;
    let t = 0;
    const drawFrame = (dt: number) => {
      t += dt;
      gl!.clearColor(0, 0, 0, 0);
      gl!.clear(gl!.COLOR_BUFFER_BIT);
      gl!.uniform1f(uTime, t);
      gl!.uniform2f(uParallax, px, py);
      gl!.drawArrays(gl!.POINTS, 0, count);
    };

    const loop = () => {
      if (reducedMotion || document.hidden) {
        animId = null;
        return;
      }
      drawFrame(0.016);
      animId = window.requestAnimationFrame(loop);
    };

    drawFrame(0);
    if (!reducedMotion && !document.hidden) {
      animId = window.requestAnimationFrame(loop);
    }

    const onVis = () => {
      if (!document.hidden && !reducedMotion && animId === null) {
        animId = window.requestAnimationFrame(loop);
      }
    };

    window.addEventListener('resize', resize);
    window.addEventListener('pointermove', onPointerMove, { passive: true });
    document.addEventListener('visibilitychange', onVis);

    return () => {
      if (animId !== null) window.cancelAnimationFrame(animId);
      window.removeEventListener('resize', resize);
      window.removeEventListener('pointermove', onPointerMove);
      document.removeEventListener('visibilitychange', onVis);
      gl?.deleteBuffer(buf);
      gl?.deleteProgram(prog);
      gl?.deleteShader(vs);
      gl?.deleteShader(fs);
    };
  }, [reducedMotion, onUnsupported]);

  return (
    <canvas
      ref={canvasRef}
      data-testid="cinematic-webgl-canvas"
      className="absolute inset-0 w-full h-full pointer-events-none"
      aria-hidden="true"
    />
  );
};

export default CinematicWebGLCanvas;
