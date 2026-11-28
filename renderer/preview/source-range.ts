import type { SourceRef } from '../../contracts/types.js';

/** A leading UTF-8 BOM is metadata and does not contribute to citation offsets. */
export function sourceContents(decoded:string):string {
  return decoded.startsWith('\uFEFF') ? decoded.slice(1) : decoded;
}

/** Citation offsets refer to UTF-16 code units in the decoded snapshot text. */
export function sourceRangeError({startOffset,endOffset}:SourceRef, contents?:string):string|undefined {
  if (!Number.isSafeInteger(startOffset) || !Number.isSafeInteger(endOffset) || startOffset<0 || endOffset<0) {
    return 'Source offsets must be nonnegative integers';
  }
  if (endOffset<startOffset) return 'End offset precedes start offset';
  if (endOffset===startOffset) return 'Source citation must be nonempty';
  if (contents===undefined) return;
  if (endOffset>contents.length) {
    return `Source range [${startOffset}, ${endOffset}) exceeds the snapshot length of ${contents.length} UTF-16 code units`;
  }
  const splitsCharacter = (offset:number) => {
    const previous=contents.charCodeAt(offset-1), next=contents.charCodeAt(offset);
    return previous>=0xd800 && previous<=0xdbff && next>=0xdc00 && next<=0xdfff;
  };
  if (splitsCharacter(startOffset) || splitsCharacter(endOffset)) {
    return `Source range [${startOffset}, ${endOffset}) splits a UTF-16 surrogate pair`;
  }
}
