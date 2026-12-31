import { Eyes } from "@/components/eyes";
import hero from "@/images/hero.webp";
import heroSmall from "@/images/hero-small.webp";
import hungry from "@/images/hungry.webp";
import hungrySmall from "@/images/hungry-small.webp";
import read from "@/images/read.webp";
import readSmall from "@/images/read-small.webp";
import sleep from "@/images/sleep.webp";
import sleepSmall from "@/images/sleep-small.webp";

const SCENES = {
	search: [hero, heroSmall, "object-[42%_60%]"],
	hungry: [hungry, hungrySmall, "object-[50%_55%]"],
	read: [read, readSmall, "object-[50%_60%]"],
	sleep: [sleep, sleepSmall, "object-[50%_60%]"],
} as const;

/** The fuzzy folder. It only decorates, so screen readers skip it. It fills what it is in. */
export function Scene({ name }: { name: keyof typeof SCENES }) {
	const [large, small, position] = SCENES[name];
	const place = `absolute inset-0 size-full object-cover ${position}`;
	return (
		<>
			{/* biome-ignore lint/performance/noImgElement: next/image adds a style="…", which the policy blocks */}
			<img
				src={large.src}
				srcSet={`${small.src} ${small.width}w, ${large.src} ${large.width}w`}
				sizes="(min-width: 64rem) 64vw, 100vw"
				width={large.width}
				height={large.height}
				alt=""
				className={place}
			/>
			{name === "search" && <Eyes className={place} />}
		</>
	);
}
