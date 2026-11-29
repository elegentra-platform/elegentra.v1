/* Elegentra brand pages: calm parallax, scroll tilt and reveals. Respects reduced motion. */
(function () {
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Reveal on scroll
  var items = document.querySelectorAll(".reveal");
  if (!("IntersectionObserver" in window) || reduce) {
    items.forEach(function (el) { el.classList.add("on"); });
  } else {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("on"); io.unobserve(e.target); } });
    }, { threshold: 0.12 });
    items.forEach(function (el) { io.observe(el); });
  }
  if (reduce) return;

  var floats = Array.prototype.slice.call(document.querySelectorAll("[data-depth]"));
  var tilts = Array.prototype.slice.call(document.querySelectorAll("[data-tilt]"));
  var fine = window.matchMedia && window.matchMedia("(pointer: fine)").matches;
  var mx = 0, my = 0, cx = 0, cy = 0, ticking = false;

  if (fine) {
    window.addEventListener("mousemove", function (e) {
      mx = (e.clientX / window.innerWidth - 0.5) * 2;
      my = (e.clientY / window.innerHeight - 0.5) * 2;
      request();
    }, { passive: true });
  }
  window.addEventListener("scroll", request, { passive: true });
  window.addEventListener("resize", request);

  function request() { if (!ticking) { ticking = true; requestAnimationFrame(frame); } }

  function frame() {
    ticking = false;
    // ease the pointer so movement feels soft
    cx += (mx - cx) * 0.12; cy += (my - cy) * 0.12;
    var vh = window.innerHeight;

    floats.forEach(function (el) {
      var depth = parseFloat(el.getAttribute("data-depth")) || 0.3;
      var box = el.parentElement.getBoundingClientRect();
      var scroll = -box.top * depth * 0.35;                 // drift with the section's scroll
      var px = cx * depth * 26, py = cy * depth * 18;       // follow the pointer slightly
      el.style.transform = "translate3d(" + px.toFixed(1) + "px," + (scroll + py).toFixed(1) + "px,0)";
    });

    tilts.forEach(function (el) {
      var r = el.getBoundingClientRect();
      var p = Math.min(1, Math.max(0, (vh - r.top) / (vh * 0.85)));
      var rot = (1 - p) * 14, scale = 0.94 + p * 0.06;
      el.style.transform = "rotateX(" + rot.toFixed(2) + "deg) scale(" + scale.toFixed(3) + ")";
    });

    if (Math.abs(mx - cx) > 0.002 || Math.abs(my - cy) > 0.002) request();
  }
  request();
})();
