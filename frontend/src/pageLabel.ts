import type { Page } from "./types";

export function pageLabel(page: Pick<Page, "display_name" | "title" | "url">): string {
  return page.display_name || page.title || page.url;
}
