(function () {
  // Salary Account Balance: the eye button hides or shows the amount
  var balance = document.querySelector("[data-balance]");
  var eye = document.querySelector("[data-balance-toggle]");
  if (balance && eye) {
    var amount = balance.textContent;
    eye.addEventListener("click", function () {
      var hide = eye.getAttribute("aria-pressed") !== "true";
      balance.textContent = hide ? balance.dataset.hiddenText : amount;
      eye.setAttribute("aria-pressed", hide ? "true" : "false");
      eye.setAttribute("aria-label", hide ? "Show balance" : "Hide balance");
    });
  }

  // Banner: the latest notifications, one at a time; the dots switch, and it moves on every 6 seconds
  var notices = document.querySelectorAll("[data-notice]");
  var dots = document.querySelectorAll("[data-notice-dot]");
  var current = 0;
  function show(index) {
    notices.forEach(function (notice, i) { notice.hidden = i !== index; });
    dots.forEach(function (dot, i) { dot.classList.toggle("is-active", i === index); });
    current = index;
  }
  dots.forEach(function (dot, i) { dot.addEventListener("click", function () { show(i); }); });
  if (notices.length > 1 && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    setInterval(function () { show((current + 1) % notices.length); }, 6000);
  }
})();
