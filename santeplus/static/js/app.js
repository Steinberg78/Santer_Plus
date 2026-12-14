(function () {
  "use strict";

  var sidebar = document.getElementById("sidebar");
  var menuButton = document.getElementById("mobileMenu");
  if (menuButton && sidebar) {
    menuButton.addEventListener("click", function () { sidebar.classList.toggle("open"); });
  }

  document.querySelectorAll("[data-dismiss]").forEach(function (button) {
    button.addEventListener("click", function () { button.closest(".alert").remove(); });
  });

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) { event.preventDefault(); }
    });
  });

  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function () {
      if (form.hasAttribute("data-no-lock")) { return; }
      setTimeout(function () {
        form.querySelectorAll("button[type=submit], button:not([type])").forEach(function (b) { b.disabled = true; });
      }, 0);
    });
  });

  var dateChip = document.getElementById("todayDate");
  if (dateChip) {
    dateChip.textContent = new Date().toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  }

  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.addEventListener("click", function () { window.print(); });
  });

  var idle = parseInt(document.body.getAttribute("data-idle") || "0", 10);
  var warning = document.getElementById("idleWarning");
  if (idle > 0 && warning) {
    var warnAt = Math.max(idle - 60, 30) * 1000;
    var expireAt = idle * 1000;
    var warnTimer, expireTimer;
    var arm = function () {
      clearTimeout(warnTimer); clearTimeout(expireTimer);
      warning.classList.remove("show");
      warnTimer = setTimeout(function () { warning.classList.add("show"); }, warnAt);
      expireTimer = setTimeout(function () { window.location.href = warning.getAttribute("data-login"); }, expireAt);
    };
    var keepAlive = document.getElementById("idleKeepAlive");
    if (keepAlive) {
      keepAlive.addEventListener("click", function () {
        fetch(keepAlive.getAttribute("data-ping"), { credentials: "same-origin" }).then(arm);
      });
    }
    arm();
  }
})();
