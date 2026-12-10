(function () {
  // Show / hide password
  document.querySelectorAll("[data-toggle-password]").forEach(function (button) {
    button.addEventListener("click", function () {
      var input = button.parentElement.querySelector("input");
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-pressed", String(show));
      button.setAttribute("aria-label", show ? "Hide password" : "Show password");
    });
  });

  // Six code boxes: one digit each, jump forward, Backspace jumps back, paste fills all
  var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-code-digit]"));
  boxes.forEach(function (box, i) {
    box.addEventListener("input", function () {
      box.value = box.value.replace(/\D/g, "").slice(-1);
      if (box.value && boxes[i + 1]) boxes[i + 1].focus();
    });
    box.addEventListener("keydown", function (event) {
      if (event.key === "Backspace" && !box.value && boxes[i - 1]) boxes[i - 1].focus();
    });
    box.addEventListener("paste", function (event) {
      var digits = (event.clipboardData.getData("text") || "").replace(/\D/g, "").slice(0, boxes.length);
      if (!digits) return;
      event.preventDefault();
      digits.split("").forEach(function (digit, j) { boxes[j].value = digit; });
      boxes[digits.length - 1].focus();
    });
  });
  if (boxes.length) boxes[0].focus();
})();