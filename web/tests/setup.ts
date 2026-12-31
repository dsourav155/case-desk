/** jsdom can't lay out a page, so here every screen is small. Wide ones have browser tests. */
if (typeof window !== "undefined")
	window.matchMedia = (query) =>
		Object.assign(new EventTarget(), {
			matches: false,
			media: query,
			onchange: null,
			addListener() {},
			removeListener() {},
		});
