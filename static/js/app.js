(function () {
  // Profile pop-up in the top bar: close button, copy the account number, and "Sign out?" before logging out
  var profile = document.querySelector("[data-profile]");
  if (!profile) return;
  var main = profile.querySelector("[data-profile-main]");
  var signout = profile.querySelector("[data-signout]");

  function reset() {
    if (main) main.hidden = false;
    if (signout) signout.hidden = true;
  }
  profile.addEventListener("toggle", function () { if (!profile.open) reset(); });

  var close = profile.querySelector("[data-profile-close]");
  if (close) close.addEventListener("click", function () { profile.open = false; });

  var open = profile.querySelector("[data-signout-open]");
  if (open && signout) {
    open.addEventListener("click", function (event) {
      event.preventDefault(); // ask first; without JavaScript this button signs out directly
      main.hidden = true;
      signout.hidden = false;
    });
  }
  var cancel = profile.querySelector("[data-signout-cancel]");
  if (cancel) cancel.addEventListener("click", reset);

  var copy = profile.querySelector("[data-profile-copy]");
  var copied = profile.querySelector("[data-profile-copied]");
  if (copy && navigator.clipboard) {
    copy.addEventListener("click", function () {
      navigator.clipboard.writeText(copy.dataset.profileCopy).then(function () {
        if (copied) copied.textContent = "Account number copied.";
      });
    });
  }

  // Clicking outside or pressing Escape closes it
  document.addEventListener("click", function (event) { if (profile.open && !profile.contains(event.target)) profile.open = false; });
  document.addEventListener("keydown", function (event) { if (event.key === "Escape" && profile.open) profile.open = false; });
})();

// A dropdown filter marked data-auto-submit applies as soon as a choice is made (e.g. the staff audit log)
document.querySelectorAll("[data-auto-submit]").forEach((select) => {
  select.addEventListener("change", () => select.form.submit());
});

// Copy buttons marked data-copy-text (e.g. the account ID and number on Profile & Settings)
document.querySelectorAll("[data-copy-text]").forEach((button) => {
  button.addEventListener("click", () => {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(button.dataset.copyText).then(() => {
      const note = document.querySelector("[data-copy-note]");
      if (note) note.textContent = "Copied: " + button.dataset.copyText;
    });
  });
});
