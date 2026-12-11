(function () {
  // Profile Basics: the dialling code beside the phone box follows the chosen country
  var countrySelect = document.querySelector("[data-country-select]");
  var dialCode = document.querySelector("[data-dial-code]");
  if (countrySelect && dialCode) {
    countrySelect.addEventListener("change", function () {
      dialCode.textContent = countrySelect.options[countrySelect.selectedIndex].dataset.dial;
    });
  }

  // Identity: show the Nigeria or International panel, and switch BVN / NIN wording
  var identityForm = document.querySelector("[data-identity-form]");
  if (identityForm) {
    var submit = identityForm.querySelector("[data-identity-submit]");
    var syncIdentity = function () {
      var region = identityForm.querySelector("[data-region]:checked").value;
      var idType = identityForm.querySelector("[data-id-type]:checked").value;
      identityForm.querySelectorAll("[data-region-panel]").forEach(function (panel) {
        panel.hidden = panel.dataset.regionPanel !== region;
      });
      identityForm.querySelectorAll("[data-id-type]").forEach(function (input) {
        input.closest(".tabs__tab").classList.toggle("is-active", input.checked);
      });
      identityForm.querySelectorAll("[data-help]").forEach(function (help) {
        help.hidden = help.dataset.help !== idType;
      });
      submit.textContent = region === "intl" ? "Submit for verification" : "Verify " + idType.toUpperCase();
    };
    identityForm.addEventListener("change", syncIdentity);
    syncIdentity();
  }

  // Liveness: show the camera inside the oval; Take shot captures one photo and sends the form
  var livenessForm = document.querySelector("[data-liveness-form]");
  if (livenessForm) {
    var video = livenessForm.querySelector("[data-camera-video]");
    var canvas = livenessForm.querySelector("[data-camera-canvas]");
    var status = livenessForm.querySelector("[data-camera-status]");
    var shot = livenessForm.querySelector("[data-take-shot]");
    var selfie = livenessForm.querySelector("[data-selfie]");

    if (shot.disabled) {
      status.textContent = "";
    } else if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent = "This browser cannot open a camera. Please use an up-to-date browser on a device with a camera.";
      shot.disabled = true;
    } else {
      shot.disabled = true;
      navigator.mediaDevices
        .getUserMedia({ video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 640 } }, audio: false })
        .then(function (stream) {
          video.srcObject = stream;
          status.textContent = "";
          shot.disabled = false;
        })
        .catch(function () {
          status.textContent = "Camera access was blocked. Allow camera access in your browser's address bar, then reload this page.";
        });

      shot.addEventListener("click", function () {
        // A square photo up to 640px keeps the upload small; JPEG is what the provider expects
        var size = Math.min(video.videoWidth, video.videoHeight, 640);
        if (!size) return;
        canvas.width = size;
        canvas.height = size;
        var sx = (video.videoWidth - size) / 2;
        var sy = (video.videoHeight - size) / 2;
        canvas.getContext("2d").drawImage(video, sx, sy, size, size, 0, 0, size, size);
        selfie.value = canvas.toDataURL("image/jpeg", 0.9);
        shot.disabled = true;
        shot.textContent = "Checking…";
        status.textContent = "Checking your photo with the verification provider…";
        livenessForm.submit();
      });
    }
  }
})();
