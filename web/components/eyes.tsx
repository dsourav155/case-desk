"use client";

import { useState } from "react";
import eyes from "@/images/hero-eyes.webp";
import eyesSmall from "@/images/hero-eyes-small.webp";

/**
 * The folder's moving eyes. A see-through picture of only the eyes, exactly over the still
 * one, so give it the same `className`. Whoever asked their computer for less movement
 * doesn't see it, and as it is lazy, doesn't load it either.
 */
export function Eyes({ className }: { className: string }) {
	const [moving, setMoving] = useState(true);
	return (
		<>
			{/* biome-ignore lint/performance/noImgElement: next/image adds a style="…", which the policy blocks */}
			<img
				src={eyes.src}
				srcSet={`${eyesSmall.src} ${eyesSmall.width}w, ${eyes.src} ${eyes.width}w`}
				sizes="(min-width: 64rem) 64vw, 100vw"
				width={eyes.width}
				height={eyes.height}
				alt=""
				loading="lazy"
				hidden={!moving}
				className={`${className} motion-reduce:hidden`}
			/>
			<button
				type="button"
				aria-label={moving ? "Stop the animation" : "Play the animation"}
				onClick={() => setMoving(!moving)}
				className="cell rule-t rule-l absolute right-0 bottom-0 cursor-pointer bg-page px-4! motion-reduce:hidden"
			>
				<svg aria-hidden="true" viewBox="0 0 12 12" className="size-3.5">
					<path
						d={moving ? "M1 0h3.5v12H1zM7.5 0H11v12H7.5z" : "M1 0l11 6-11 6z"}
					/>
				</svg>
			</button>
		</>
	);
}
