(function () {
  var TOP_PANEL = 10;
  var chartEl = document.getElementById("scatter-chart");
  var listEl = document.getElementById("scatter-list");
  var tooltipEl = document.getElementById("scatter-tooltip");
  var fallbackEl = document.getElementById("scatter-fallback");
  var sideEl = document.querySelector(".scatter-side");
  var explainerEl = document.getElementById("scatter-explainer");
  var stepTotal = 4;
  var stepCur = 0;
  var data = null;
  var svg = null;
  var scales = null;
  var interactive = false;

  var EXPLAINER = [
    "JR東日本管内の<strong>1,658駅</strong>（2014年時点）をプロット。<strong>横軸＝崩壊確率</strong>、<strong>縦軸＝影響スコア</strong>。",
    "破線は<strong>順位の上位25%</strong>の境界（絶対値0.5などでは切らない）。",
    "右上＝<strong>崩壊リスクも社会的影響も高い</strong>。オレンジの点が「需要統計の死角」候補。",
    "該当54駅の上位10件を右に表示。ホバーで駅名・確率・スコアを確認できる。",
  ];

  function fitStage() {
    var stage = document.getElementById("stage");
    if (!stage) {
      return;
    }
    var scale = Math.min(innerWidth / 1920, innerHeight / 1080);
    stage.style.transform = "scale(" + scale + ")";
  }

  fitStage();
  addEventListener("resize", function () {
    fitStage();
    if (data && svg) {
      drawBase();
      applyStep(false);
    }
  });

  function prefersReducedMotion() {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function showFallback() {
    if (!fallbackEl) {
      return;
    }
    chartEl.classList.add("hidden");
    fallbackEl.style.display = "block";
    if (explainerEl) {
      explainerEl.innerHTML = EXPLAINER[EXPLAINER.length - 1];
    }
  }

  function updateExplainer() {
    if (!explainerEl) {
      return;
    }
    var index = Math.max(0, Math.min(stepCur, EXPLAINER.length - 1));
    explainerEl.innerHTML = EXPLAINER[index];
  }

  function whenChartReady(callback) {
    function attempt() {
      if ((chartEl.clientWidth || 0) > 0 && (chartEl.clientHeight || 0) > 0) {
        callback();
        return;
      }
      requestAnimationFrame(attempt);
    }
    attempt();
  }

  function drawBase() {
    var width = chartEl.clientWidth || 1200;
    var height = chartEl.clientHeight || 620;
    var margin = { top: 40, right: 36, bottom: 56, left: 68 };
    chartEl.innerHTML = "";
    tooltipEl = document.createElement("div");
    tooltipEl.className = "scatter-tooltip";
    tooltipEl.id = "scatter-tooltip";
    chartEl.appendChild(tooltipEl);

    svg = d3
      .select(chartEl)
      .append("svg")
      .attr("viewBox", "0 0 " + width + " " + height)
      .attr("width", width)
      .attr("height", height);

    scales = {
      x: d3
        .scaleLinear()
        .domain(d3.extent(data.points, function (d) { return d.collapse_prob; }))
        .range([margin.left, width - margin.right])
        .nice(),
      y: d3
        .scaleLinear()
        .domain(d3.extent(data.points, function (d) { return d.impact_score; }))
        .range([height - margin.bottom, margin.top])
        .nice(),
      width: width,
      height: height,
      margin: margin,
    };

    var xCut = scales.x(data.meta.prob_cutoff);
    var yCut = scales.y(data.meta.impact_cutoff);

    svg
      .append("rect")
      .attr("class", "quadrant-shade")
      .attr("x", xCut)
      .attr("y", scales.margin.top)
      .attr("width", width - margin.right - xCut)
      .attr("height", yCut - margin.top);

    svg
      .append("g")
      .attr("class", "grid")
      .call(
        d3
          .axisLeft(scales.y)
          .ticks(6)
          .tickSize(-(width - margin.left - margin.right))
          .tickFormat("")
      )
      .attr("transform", "translate(" + margin.left + ",0)")
      .selectAll("line")
      .attr("stroke", "#ffd9bf");

    svg
      .append("g")
      .attr("transform", "translate(0," + (height - margin.bottom) + ")")
      .call(d3.axisBottom(scales.x).ticks(6))
      .selectAll("text")
      .attr("class", "axis-tick");

    svg
      .append("g")
      .attr("transform", "translate(" + margin.left + ",0)")
      .call(d3.axisLeft(scales.y).ticks(6))
      .selectAll("text")
      .attr("class", "axis-tick");

    svg
      .append("text")
      .attr("class", "axis-label")
      .attr("x", width / 2)
      .attr("y", height - 12)
      .attr("text-anchor", "middle")
      .text("崩壊確率（機械学習）");

    svg
      .append("text")
      .attr("class", "axis-label")
      .attr("transform", "rotate(-90)")
      .attr("x", -(height / 2))
      .attr("y", 20)
      .attr("text-anchor", "middle")
      .text("影響スコア（GIS）");

    svg
      .append("line")
      .attr("class", "cut-line cut-v")
      .attr("x1", xCut)
      .attr("x2", xCut)
      .attr("y1", margin.top)
      .attr("y2", height - margin.bottom);

    svg
      .append("line")
      .attr("class", "cut-line cut-h")
      .attr("x1", margin.left)
      .attr("x2", width - margin.right)
      .attr("y1", yCut)
      .attr("y2", yCut);

    svg
      .append("text")
      .attr("class", "scatter-annotation ann-top")
      .attr("x", xCut + 12)
      .attr("y", margin.top + 22)
      .text("上位25%");

    svg
      .append("text")
      .attr("class", "scatter-annotation ann-right")
      .attr("x", width - margin.right - 8)
      .attr("y", yCut - 10)
      .attr("text-anchor", "end")
      .text("上位25%");

    svg
      .append("text")
      .attr("class", "scatter-annotation ann-quadrant")
      .attr("x", xCut + (width - margin.right - xCut) / 2)
      .attr("y", margin.top + (yCut - margin.top) / 2 + 6)
      .attr("text-anchor", "middle")
      .text("需要統計の死角");

    svg
      .selectAll(".point")
      .data(data.points)
      .enter()
      .append("circle")
      .attr("class", function (d) {
        return "point " + (d.is_blind_spot ? "point-blind" : "point-other");
      })
      .attr("cx", function (d) { return scales.x(d.collapse_prob); })
      .attr("cy", function (d) { return scales.y(d.impact_score); })
      .attr("r", function (d) { return d.is_blind_spot ? 6 : 3.5; })
      .attr("opacity", 0)
      .on("mouseenter", function (event, d) {
        if (!interactive) {
          return;
        }
        highlightStation(d.station_id);
        showTooltip(event, d);
      })
      .on("mousemove", function (event, d) {
        if (!interactive) {
          return;
        }
        showTooltip(event, d);
      })
      .on("mouseleave", function () {
        if (!interactive) {
          return;
        }
        clearHighlight();
        hideTooltip();
      });
  }

  function showTooltip(event, point) {
    tooltipEl.innerHTML =
      "<strong>" + point.name + "</strong><br>" +
      point.pref + "<br>" +
      "崩壊確率: " + point.collapse_prob.toFixed(4) + "<br>" +
      "影響スコア: " + point.impact_score.toFixed(4);
    var rect = chartEl.getBoundingClientRect();
    tooltipEl.style.left = event.clientX - rect.left + 12 + "px";
    tooltipEl.style.top = event.clientY - rect.top + 12 + "px";
    tooltipEl.classList.add("visible");
  }

  function hideTooltip() {
    tooltipEl.classList.remove("visible");
  }

  function highlightStation(stationId) {
    d3.selectAll(".point").attr("opacity", function (d) {
      if (!interactive) {
        return d.is_blind_spot ? 0.95 : 0.45;
      }
      if (d.station_id === stationId) {
        return 1;
      }
      return d.is_blind_spot ? 0.55 : 0.2;
    });
    if (listEl) {
      listEl.querySelectorAll("li").forEach(function (item) {
        item.classList.toggle("active", item.dataset.stationId === stationId);
      });
    }
  }

  function clearHighlight() {
    applyPointOpacity(false);
    if (listEl) {
      listEl.querySelectorAll("li").forEach(function (item) {
        item.classList.remove("active");
      });
    }
  }

  function applyPointOpacity(animate) {
    var duration = animate === false ? 0 : 450;
    d3.selectAll(".point-other")
      .transition()
      .duration(duration)
      .attr("opacity", stepCur >= 1 ? 0.45 : 0);
    d3.selectAll(".point-blind")
      .transition()
      .duration(duration)
      .attr("opacity", stepCur >= 4 ? 0.95 : stepCur >= 3 ? 0.2 : 0);
    if (stepCur < 1) {
      d3.selectAll(".point").attr("opacity", 0);
    }
  }

  function applyStep(animate) {
    if (!svg) {
      updateExplainer();
      return;
    }
    applyPointOpacity(animate);
    svg.select(".quadrant-shade").classed("visible", stepCur >= 3);
    svg.selectAll(".cut-line").classed("visible", stepCur >= 2);
    svg.selectAll(".ann-top, .ann-right").classed("visible", stepCur >= 2);
    svg.select(".ann-quadrant").classed("visible", stepCur >= 3);
    if (sideEl) {
      sideEl.classList.toggle("hidden", stepCur < 4);
    }
    interactive = stepCur >= 4;
    updateExplainer();
  }

  function renderList() {
    if (!listEl || !data) {
      return;
    }
    listEl.innerHTML = "";
    data.blind_spots.slice(0, TOP_PANEL).forEach(function (point) {
      var item = document.createElement("li");
      item.dataset.stationId = point.station_id;
      item.textContent =
        point.name + "（崩壊確率 " + point.collapse_prob.toFixed(3) + "）";
      listEl.appendChild(item);
    });
  }

  function stepForward() {
    if (stepCur < stepTotal) {
      stepCur += 1;
      applyStep(true);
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

  fetch("../data/scatter.json")
    .then(function (response) {
      if (!response.ok) {
        throw new Error("scatter.json missing");
      }
      return response.json();
    })
    .then(function (payload) {
      data = payload;
      renderList();
      if (prefersReducedMotion()) {
        stepCur = stepTotal;
        showFallback();
        return;
      }
      whenChartReady(function () {
        drawBase();
        applyStep(false);
      });
    })
    .catch(function () {
      showFallback();
    });
})();
