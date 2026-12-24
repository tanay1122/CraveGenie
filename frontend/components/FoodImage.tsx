"use client";

import Image from "next/image";
import { useState } from "react";
import { FALLBACK_DISH_IMAGE } from "@/lib/images";

export default function FoodImage({
  src,
  alt,
  sizes = "(max-width: 768px) 100vw, 33vw",
  priority = false,
  className = "object-cover",
  fallback = FALLBACK_DISH_IMAGE,
}: {
  src: string;
  alt: string;
  sizes?: string;
  priority?: boolean;
  className?: string;
  fallback?: string;
}) {
  const [failed, setFailed] = useState(false);
  const finalSrc = !src || failed ? fallback : src;
  return (
    <Image
      src={finalSrc}
      alt={alt}
      fill
      sizes={sizes}
      priority={priority}
      className={className}
      onError={() => {
        if (!failed) setFailed(true);
      }}
    />
  );
}
