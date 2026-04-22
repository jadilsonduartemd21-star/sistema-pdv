document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const question = form.getAttribute("data-confirm") || "Confirmar?";
      if (!window.confirm(question)) {
        event.preventDefault();
      }
    });
  });
});
