"use strict";
MB.header("help");
// both languages are written out in the page: keep the one of the user
for (const article of document.querySelectorAll("article[data-lang]")) {
  if (article.dataset.lang === MB.lang) article.hidden = false;
  else article.remove();  // its ids exist twice otherwise
}
if (MB.lang === "en") document.title = "modbridge – Guide";
// opened with #section: the page was scrolled before the other language was removed
const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
if (target) target.scrollIntoView();
