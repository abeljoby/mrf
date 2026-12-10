document.addEventListener("click", event => {
  const selector = document.querySelector("details.profile[open]");
  if (selector && !event.composedPath().includes(selector)) selector.open = false;
});
