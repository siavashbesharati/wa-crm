/**
 * Persian folding for search inputs.
 *
 * An Android keyboard produces ك و ي and a tatweel where our text has ک/ی and a ZWNJ; compared raw
 * those never match, and a correct search reads as a missing entry. ZWNJ becomes a space, so
 * «آب‌سردکن» is two words and answers to «سردکن» — while `squash` removes the spaces again for
 * whole-phrase matching.
 */
export function foldFa(raw: string): string {
  return raw
    .replace(/[\u200b-\u200f]/g, " ")
    .replace(/\u0640/g, "")
    .replace(/[إأآٱ]/g, "ا")
    .replace(/[يى]/g, "ی")
    .replace(/ك/g, "ک")
    .replace(/ة/g, "ه")
    .replace(/[\u064b-\u0652\u0670]/g, "")
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .toLowerCase();
}

export function squash(raw: string): string {
  return foldFa(raw).replace(/\s+/g, "");
}

/** Matchable words. Punctuation and the folded ZWNJ are both breaks. */
export function tokens(raw: string): string[] {
  return foldFa(raw).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
}
