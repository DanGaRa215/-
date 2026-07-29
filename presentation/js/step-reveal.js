(function () {
  function fitStage() {
    var stage = document.getElementById("stage");
    if (!stage) {
      return;
    }
    var scale = Math.min(innerWidth / 1920, innerHeight / 1080);
    stage.style.transform = "scale(" + scale + ")";
  }

  fitStage();
  addEventListener("resize", fitStage);

  var stepTotal = parseInt(document.body.dataset.steps || "0", 10);
  var stepCur = 0;

  function revealGroup(group) {
    document.querySelectorAll('[data-stepgroup="' + group + '"]').forEach(function (el) {
      el.classList.add("revealed");
      el.style.animationPlayState = "running";
    });
  }

  function stepForward() {
    if (stepCur < stepTotal) {
      stepCur += 1;
      revealGroup(stepCur);
      return true;
    }
    return false;
  }

  window.addEventListener("message", function (event) {
    if (!event.data || event.data.type !== "deckAdvance") {
      return;
    }
    if (!stepForward()) {
      try {
        parent.postMessage({ type: "deckAdvanceDone" }, "*");
      } catch (_error) {
        /* noop */
      }
    }
  });

  addEventListener("click", function () {
    if (!stepForward()) {
      try {
        parent.postMessage({ type: "deckAdvanceDone" }, "*");
      } catch (_error) {
        location.reload();
      }
    }
  });
})();
