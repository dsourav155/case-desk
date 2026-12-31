import { type Dispatch, type SetStateAction, useEffect, useState } from "react";
import { type Problem, type Reply, resultOf } from "@/lib/problem";

interface Part<T> {
	items: T[];
	next_cursor: string | null;
}

export interface List<T> {
	/** Undefined while loading. */
	items: T[] | undefined;
	setItems: Dispatch<SetStateAction<T[] | undefined>>;
	problem: Problem | undefined;
	/** Loads the next part, if there is one. */
	more: (() => void) | undefined;
	/** Loads the first part again, if that went wrong. */
	again: (() => void) | undefined;
}

/** A list from the API that comes in parts. `idOf` tells its items apart. */
export function useList<T>(
	idOf: (item: T) => string,
	load: (
		cursor?: string,
	) => Promise<{ value: Part<T>; problem?: undefined } | { problem: Problem }>,
): List<T> {
	const [items, setItems] = useState<T[]>();
	const [cursor, setCursor] = useState<string | null>(null);
	const [problem, setProblem] = useState<Problem>();

	/** What is there already stays, because it may have been added while this was loading. */
	function add(part: Part<T>) {
		setItems((before = []) => {
			const known = new Set(before.map(idOf));
			return [...before, ...part.items.filter((it) => !known.has(idOf(it)))];
		});
		setCursor(part.next_cursor);
	}

	async function next(after?: string) {
		setCursor(null); // so that pressing twice loads it once
		setProblem(undefined);
		const found = await load(after);
		setProblem(found.problem);
		if (found.problem) return setCursor(after ?? null);
		add(found.value);
	}

	// biome-ignore lint/correctness/useExhaustiveDependencies: the first part, once
	useEffect(() => {
		let left = false;
		load().then((found) => {
			if (left) return;
			setProblem(found.problem);
			if (found.problem) return;
			add(found.value);
		});
		return () => {
			left = true;
		};
	}, []);

	return {
		items,
		setItems,
		problem,
		more: cursor ? () => next(cursor) : undefined,
		again: problem && !cursor ? () => next() : undefined,
	};
}

/** For a list that the API gives all at once. */
export function whole<T>(reply: Reply<T[]>) {
	const { value, problem } = resultOf(reply);
	return value ? { value: { items: value, next_cursor: null } } : { problem };
}
