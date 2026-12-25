/**
 * ItemImage: an item's picture, fetched by the application with the sign-in token.
 *
 * GET /wcapi/_image/item/<ida>/<size>.jpg. A bare <img> address carries no token, so the server
 * answers it as a visitor and shows an unpublished item's picture to no one (Bill, 2026-12-25,
 * Q563 and Q645). Every screen shows item pictures through this component, so staff see the
 * pictures of the items they may see. One fetch per picture per page: the object URLs are kept.
 *
 * LastChecked: 2026-12-25 | WhereUsed: every item picture | WhoCreated: Claude
 */
import React, { useEffect, useState } from "react";
import apiClient from "@/api/axios";

export type ItemImageSize = "tn" | "md" | "hires";

const NO_IMAGE = "/images/no-image.svg";
const KEEP = 400;
const kept = new Map<string, Promise<string>>();

function itemImagePath(ida: string, size: ItemImageSize): string {
  return `/wcapi/_image/item/${encodeURIComponent(ida)}/${size}.jpg`;
}

/** The picture as an object URL. Rejects when the server does not answer with one. */
function fetchItemImage(ida: string, size: ItemImageSize): Promise<string> {
  const path = itemImagePath(ida, size);
  let found = kept.get(path);
  if (!found) {
    found = apiClient.get(path, { responseType: "blob" }).then((res) => URL.createObjectURL(res.data as Blob));
    found.catch(() => kept.delete(path));
    kept.set(path, found);
    if (kept.size > KEEP) {
      const [oldest, url] = kept.entries().next().value as [string, Promise<string>];
      kept.delete(oldest);
      url.then((u) => URL.revokeObjectURL(u)).catch(() => undefined);
    }
  }
  return found;
}

type Props = Omit<React.ImgHTMLAttributes<HTMLImageElement>, "src" | "onError"> & {
  ida: string;
  size: ItemImageSize;
  /** When there is no picture to show: the no-image drawing (default), or nothing. */
  missing?: "drawing" | "hidden";
};

const ItemImage: React.FC<Props> = ({ ida, size, missing = "drawing", alt = "", ...img }) => {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let stale = false;
    setSrc(null); setFailed(false);
    if (!ida) { setFailed(true); return; }
    fetchItemImage(ida, size)
      .then((url) => { if (!stale) setSrc(url); })
      .catch(() => { if (!stale) setFailed(true); });
    return () => { stale = true; };
  }, [ida, size]);

  if (failed && missing === "hidden") return null;
  if (!src && !failed) return <img alt={alt} {...img} />;
  return <img alt={alt} {...img} src={failed ? NO_IMAGE : (src as string)} onError={() => setFailed(true)} />;
};

export default ItemImage;
