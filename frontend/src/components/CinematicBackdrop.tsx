import React, { Suspense, lazy, useEffect, useState } from 'react';
import { useNotice } from '../context/NoticeContext';

const LazyWebGLCanvas = lazy(() => import('./CinematicWebGLCanvas'));

/**
 * 4-theme atmospheric & optional WebGL backdrop.
 * - Disabled in high-contrast mode.
 * - Respects both system prefers-reduced-motion and app reducedMotion preference.
 * - Falls back cleanly to CSS volumetric atmosphere when WebGL is unavailable.
 */
export const CinematicBackdrop: React.FC = () => {
  const { theme, accessibilityPrefs } = useNotice();
  const [webglFailed, setWebglFailed] = useState(false);
  const [systemReducedMotion, setSystemReducedMotion] = useState<boolean>(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (e: MediaQueryListEvent) => setSystemReducedMotion(e.matches);
    if (mq.addEventListener) {
      mq.addEventListener('change', onChange);
      return () => mq.removeEventListener('change', onChange);
    }
    return undefined;
  }, []);

  if (accessibilityPrefs?.highContrast) {
    return null;
  }

  const reducedMotion = Boolean(accessibilityPrefs?.reducedMotion || systemReducedMotion);
  const isDark = theme === 'dark';
  const isWarm = Boolean(accessibilityPrefs?.warmBackground);

  return (
    <div
      id="cinematic-bg-root"
      data-testid="cinematic-backdrop"
      className="fixed inset-0 pointer-events-none overflow-hidden z-0"
      aria-hidden="true"
    >
      {isDark ? (
        <>
          <div
            className="absolute inset-0"
            style={{
              background:
                'radial-gradient(circle at 22% 18%, rgba(16, 48, 92, 0.72) 0%, rgba(7, 20, 38, 0.96) 52%, #040B16 100%)',
            }}
          />
          {!reducedMotion && !webglFailed && (
            <Suspense fallback={null}>
              <LazyWebGLCanvas
                reducedMotion={reducedMotion}
                onUnsupported={() => setWebglFailed(true)}
              />
            </Suspense>
          )}
          <div className="volumetric-beam-1 absolute -top-1/4 -left-1/4 w-[95vw] h-[65vh] blur-[90px]" />
          <div className="volumetric-beam-2 absolute -bottom-1/4 -right-1/4 w-[90vw] h-[60vh] blur-[95px]" />
          <div className="ambient-core-pulse absolute top-[12%] left-[34%] w-[34rem] h-72 rounded-full bg-cyan-400/10 blur-[120px]" />
          <div
            className="ambient-core-pulse absolute bottom-[10%] right-[18%] w-[30rem] h-72 rounded-full bg-emerald-500/10 blur-[120px]"
            style={{ animationDelay: '-8s' }}
          />
          <div
            className="absolute inset-0"
            style={{
              background: 'radial-gradient(ellipse at center, transparent 48%, rgba(4, 11, 22, 0.58) 100%)',
            }}
          />
        </>
      ) : (
        <>
          <div
            className="absolute inset-0"
            style={{
              background: isWarm
                ? 'radial-gradient(circle at 18% 12%, rgba(245, 158, 11, 0.08) 0%, rgba(250, 246, 238, 0.92) 55%, #FAF6EE 100%)'
                : 'radial-gradient(circle at 18% 12%, rgba(8, 120, 93, 0.08) 0%, rgba(244, 248, 252, 0.94) 55%, #F4F8FC 100%)',
            }}
          />
          <div className="ambient-core-pulse absolute top-[8%] right-[12%] w-96 h-64 rounded-full bg-teal-500/5 blur-[90px]" />
        </>
      )}
    </div>
  );
};
