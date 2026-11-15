/* Khởi động Lottie cho các <div data-lottie="kit/animations/*.json">.
   File này được Dockerfile nối sau lottie_light.min.js để cả player và phần khởi
   động nằm trong đúng MỘT script kit/vendor/lottie.min.js mà static_check cho phép.
   Không gọi mạng: chỉ nạp JSON tương đối trong kit/animations/ do HyperFrames phục vụ
   từ thư mục dựng. Animation lỗi bị bỏ qua để cảnh vẫn dựng. */
(function () {
  "use strict";

  function boot() {
    if (!window.lottie) {
      return;
    }
    var nodes = document.querySelectorAll("[data-lottie]");
    for (var index = 0; index < nodes.length; index += 1) {
      var container = nodes[index];
      var path = container.getAttribute("data-lottie");
      if (!path || path.indexOf("kit/animations/") !== 0 || !/\.json$/.test(path)) {
        continue;
      }
      var speed = parseFloat(container.getAttribute("data-lottie-speed") || "1");
      if (!isFinite(speed) || speed <= 0) {
        speed = 1;
      }
      try {
        var animation = window.lottie.loadAnimation({
          container: container,
          renderer: "svg",
          loop: container.hasAttribute("data-lottie-loop"),
          autoplay: true,
          path: path,
          rendererSettings: { preserveAspectRatio: "xMidYMid meet" }
        });
        animation.setSpeed(speed);
      } catch (error) {
        /* Giữ cảnh dựng được kể cả khi một animation hỏng. */
      }
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
