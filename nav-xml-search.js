(function () {
  if (window.HouseLearningSiteRuntime?.ready || document.querySelector('script[data-houselearning-runtime="true"]')) return;
  const currentScript = document.currentScript;
  const isLocalPreview = /^(localhost|127\.0\.0\.1|::1)$/.test(window.location.hostname);
  const script = document.createElement('script');
  script.src = isLocalPreview && currentScript
    ? new URL('site-runtime.js', currentScript.src).href
    : 'https://www.houselearning.org/home/site-runtime.js';
  script.defer = true;
  script.dataset.houselearningRuntime = 'true';
  document.head.append(script);
})();
