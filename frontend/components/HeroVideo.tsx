"use client";

import { useEffect, useRef, useState } from "react";

const POSTER = "/images/grok-video-e30bbcce-72c2-4bfc-b3fd-9662ba194512.jpg";
const SOURCE = "/videos/grok-video-e30bbcce-72c2-4bfc-b3fd-9662ba194512.mp4";

/**
 * The koi artwork. The poster image is always rendered first.
 * The video is mounted only on wider screens with motion allowed, so small
 * screens and reduced-motion visitors never download it. If playback fails,
 * the poster stays as the fallback.
 */
export function HeroVideo({ className }: { className?: string }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [showVideo, setShowVideo] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    const narrow = window.matchMedia("(max-width: 760px)");

    const sync = () => {
      if (reduce.matches || narrow.matches) {
        setShowVideo(false);
        return;
      }
      const probe = document.createElement("video");
      if (!probe.canPlayType("video/mp4")) {
        setFailed(true);
        setShowVideo(false);
        return;
      }
      setFailed(false);
      setShowVideo(true);
    };

    sync();
    reduce.addEventListener("change", sync);
    narrow.addEventListener("change", sync);
    return () => {
      reduce.removeEventListener("change", sync);
      narrow.removeEventListener("change", sync);
    };
  }, []);

  useEffect(() => {
    const video = ref.current;
    if (!video || !showVideo) return;
    video.muted = true;
    video.play().catch(() => {
      // Autoplay refused: the poster frame stays visible.
    });
  }, [showVideo]);

  return (
    <>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        className={className}
        src={POSTER}
        alt=""
        aria-hidden="true"
        decoding="async"
        fetchPriority="high"
      />
      {showVideo && !failed ? (
        <video
          ref={ref}
          className={className}
          poster={POSTER}
          preload="auto"
          autoPlay
          muted
          loop
          playsInline
          aria-hidden="true"
          tabIndex={-1}
          disablePictureInPicture
          onError={() => setFailed(true)}
        >
          <source src={SOURCE} type="video/mp4" />
        </video>
      ) : null}
    </>
  );
}
