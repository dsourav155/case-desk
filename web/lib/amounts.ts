export const count = (number: number) => number.toLocaleString("en");

/** Model calls cost fractions of a cent, so small amounts get more digits. */
export function inDollars(amount: number): string {
	if (amount === 0) return "$0";
	if (amount < 0.0001) return "less than $0.0001";
	return `$${amount.toFixed(amount < 1 ? 4 : 2)}`;
}

export const inSeconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;
