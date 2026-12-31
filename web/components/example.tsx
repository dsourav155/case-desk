import { EXAMPLE } from "@/lib/example";

/** What the app does, in one look: a question, a sentence of its answer, and the proof. */
export function Example() {
	const { question, sentence, document, page, before, quote, after } = EXAMPLE;
	return (
		<section aria-labelledby="example" className="rule-t">
			<h2 id="example" className="cell rule-b justify-between">
				A real example <span aria-hidden>↓</span>
			</h2>
			<div className="grid md:grid-cols-2">
				<div className="flex flex-col gap-6 p-5 pt-8 pb-10">
					<h3 className="heading text-balance">{question}</h3>
					<p className="max-w-prose text-lg leading-snug">{sentence}</p>
				</div>
				<figure className="flex flex-col gap-6 p-5 pt-8 pb-10 max-md:rule-t md:rule-l">
					<blockquote className="max-w-prose font-serif text-lg leading-relaxed">
						{before}
						<mark className="box-decoration-clone bg-marked py-0.5 text-ink">
							{quote}
						</mark>
						{after}
					</blockquote>
					<figcaption className="text-sm">
						The proof: page {page}, {document}
					</figcaption>
				</figure>
			</div>
		</section>
	);
}
