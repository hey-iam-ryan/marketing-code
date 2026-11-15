/* Project-owned seekable runner for the single Lottie shape asset in this kit. */
(function () {
  "use strict";

  var animationPath = "kit/animations/mood-sparkle.json";
  var animationName = "video-factory-mood-sparkle";
  var embedded = window.__VIDEO_FACTORY_LOTTIE_DATA__ || {};
  var installedStyle = false;

  function propertyValue(property, fallback) {
    return property && Object.prototype.hasOwnProperty.call(property, "k")
      ? property.k
      : fallback;
  }

  function sampleProperty(property, frame, fallback) {
    var keyframes = propertyValue(property, fallback);
    if (
      !Array.isArray(keyframes)
      || !keyframes.length
      || !keyframes[0]
      || typeof keyframes[0] !== "object"
    ) {
      return keyframes;
    }

    for (var index = 0; index < keyframes.length; index += 1) {
      var current = keyframes[index];
      var next = keyframes[index + 1];
      if (!next || frame <= next.t) {
        var start = Array.isArray(current.s) ? current.s : fallback;
        var end = Array.isArray(current.e)
          ? current.e
          : next && Array.isArray(next.s)
            ? next.s
            : start;
        var span = next ? next.t - current.t : 0;
        var ratio = span > 0 ? Math.max(0, Math.min(1, (frame - current.t) / span)) : 0;
        return start.map(function (value, component) {
          return value + ((end[component] === undefined ? value : end[component]) - value) * ratio;
        });
      }
    }
    return fallback;
  }

  function keyframeTimes(layer) {
    var values = Object.create(null);
    [layer.ks.o, layer.ks.r, layer.ks.s].forEach(function (property) {
      var frames = propertyValue(property, []);
      if (!Array.isArray(frames)) return;
      frames.forEach(function (frame) {
        if (frame && typeof frame.t === "number") values[frame.t] = true;
      });
    });
    return Object.keys(values).map(Number).sort(function (left, right) {
      return left - right;
    });
  }

  function cssKeyframes(animation) {
    var layer = animation.layers[0];
    var totalFrames = animation.op - animation.ip;
    var times = keyframeTimes(layer);
    var frames = times.map(function (frame) {
      var percent = ((frame - animation.ip) / totalFrames) * 100;
      var opacity = sampleProperty(layer.ks.o, frame, [100])[0] / 100;
      var rotation = sampleProperty(layer.ks.r, frame, [0])[0];
      var scale = sampleProperty(layer.ks.s, frame, [100, 100, 100]);
      return percent.toFixed(4) + "% { opacity: " + opacity.toFixed(4) + "; transform: rotate(" +
        rotation.toFixed(3) + "deg) scale(" + (scale[0] / 100).toFixed(4) + ", " +
        (scale[1] / 100).toFixed(4) + "); }";
    });
    return "@keyframes " + animationName + " {" + frames.join("\n") + "}";
  }

  function findShape(layer, type) {
    for (var groupIndex = 0; groupIndex < layer.shapes.length; groupIndex += 1) {
      var group = layer.shapes[groupIndex];
      if (!Array.isArray(group.it)) continue;
      for (var itemIndex = 0; itemIndex < group.it.length; itemIndex += 1) {
        if (group.it[itemIndex].ty === type) return group.it[itemIndex];
      }
    }
    return null;
  }

  function starPath(width, height, points, outerRadius, innerRadius) {
    var centerX = width / 2;
    var centerY = height / 2;
    var commands = [];
    for (var index = 0; index < points * 2; index += 1) {
      var radius = index % 2 === 0 ? outerRadius : innerRadius;
      var angle = -Math.PI / 2 + index * Math.PI / points;
      var x = centerX + Math.cos(angle) * radius;
      var y = centerY + Math.sin(angle) * radius;
      commands.push((index === 0 ? "M" : "L") + x.toFixed(3) + " " + y.toFixed(3));
    }
    commands.push("Z");
    return commands.join(" ");
  }

  function colorHex(color) {
    return "#" + color.slice(0, 3).map(function (channel) {
      return Math.round(channel * 255).toString(16).padStart(2, "0");
    }).join("");
  }

  function addAnimation(element, animation) {
    if (!animation || animation.layers.length !== 1) return;
    var layer = animation.layers[0];
    var star = findShape(layer, "sr");
    var fill = findShape(layer, "fl");
    if (!star || !fill) return;

    if (!installedStyle) {
      var style = document.createElement("style");
      style.textContent = cssKeyframes(animation);
      document.head.appendChild(style);
      installedStyle = true;
    }

    var svgNamespace = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(svgNamespace, "svg");
    svg.setAttribute("viewBox", "0 0 " + animation.w + " " + animation.h);
    svg.setAttribute("width", "100%");
    svg.setAttribute("height", "100%");
    svg.setAttribute("aria-hidden", "true");

    var path = document.createElementNS(svgNamespace, "path");
    path.setAttribute("d", starPath(
      animation.w,
      animation.h,
      propertyValue(star.pt, 4),
      propertyValue(star.or, 24),
      propertyValue(star.ir, 11)
    ));
    path.setAttribute("fill", colorHex(propertyValue(fill.c, [0.9608, 0.6196, 0.0431, 1])));
    path.style.transformBox = "view-box";
    path.style.transformOrigin = "50% 50%";
    path.style.animationName = animationName;
    path.style.animationDuration = ((animation.op - animation.ip) / animation.fr) + "s";
    path.style.animationTimingFunction = "linear";
    path.style.animationFillMode = "both";
    svg.appendChild(path);
    element.replaceChildren(svg);
  }

  function mountAnimations() {
    var animation = embedded[animationPath];
    if (!animation) return;
    var elements = document.querySelectorAll('[data-lottie-src="' + animationPath + '"]');
    for (var index = 0; index < elements.length; index += 1) {
      addAnimation(elements[index], animation);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountAnimations, { once: true });
  } else {
    mountAnimations();
  }
}());
