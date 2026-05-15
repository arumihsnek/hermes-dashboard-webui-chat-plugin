(function () {
  'use strict';
  var h = window.__HERMES_PLUGIN_SDK__.React.createElement;
  var hooks = window.__HERMES_PLUGIN_SDK__.hooks;
  var PLUGINS = window.__HERMES_PLUGINS__;
  var useLayoutEffect = hooks.useLayoutEffect || hooks.useEffect;
  var useEffect = hooks.useEffect;
  var useRef = hooks.useRef;
  var useState = hooks.useState;

  // ── Persistent iframe at body level (never moves) ──────────────
  var _wrapper = null;
  var _iframe = null;
  var _ready = false;
  var _queue = [];
  var _savedPath = '';
  var _scrollPos = 0;

  function setup() {
    if (_wrapper) return;
    _wrapper = document.createElement('div');
    _wrapper.id = 'hermes-chat-wrapper';
    _wrapper.style.cssText = 'position:fixed;left:-9999px;top:0;width:100%;height:100%;z-index:5;pointer-events:none;';

    _iframe = document.createElement('iframe');
    _iframe.src = '/webui/';
    _iframe.title = 'Hermes Chat';
    _iframe.style.cssText = 'width:100%;height:100%;border:none;display:block;';

    _iframe.onload = function () {
      _ready = true;
      injectTheme();
      injectOverlay();
      if (_savedPath) {
        try { _iframe.contentWindow.history.replaceState(null, '', _savedPath); } catch(e) {}
      }
      setTimeout(function () {
        if (_scrollPos) {
          var d = getDoc();
          if (d) {
            var m = d.querySelector('.messages-inner') || d.querySelector('.messages');
            if (m) m.scrollTop = _scrollPos;
          }
        }
      }, 80);
      _queue.forEach(function (fn) { try { fn(); } catch(e) {} });
      _queue = [];
    };
    _wrapper.appendChild(_iframe);
    document.body.appendChild(_wrapper);
  }

  function getDoc() {
    try { return _iframe.contentDocument || _iframe.contentWindow.document; } catch(e) {}
    return null;
  }

  function updatePosition() {
    if (!_wrapper) return;
    var sidebar = document.getElementById('app-sidebar');
    var isDesktop = window.innerWidth >= 1024;
    var sw = sidebar && isDesktop ? sidebar.offsetWidth : 0;
    _wrapper.style.left = sw + 'px';
    _wrapper.style.width = (sw > 0 ? 'calc(100% - ' + sw + 'px)' : '100%');
    // On mobile: push below dashboard mobile header (h-12 = 48px, z-index 40)
    // so the WebUI's own compact header (with session title) is fully visible
    var mh = 0;
    if (!isDesktop) {
      var mobileHeader = document.querySelector('header.lg\\:hidden');
      if (mobileHeader) mh = mobileHeader.offsetHeight;
    }
    _wrapper.style.top = mh + 'px';
    _wrapper.style.height = (mh > 0 ? 'calc(100% - ' + mh + 'px)' : '100%');
  }

  // ── Dynamic theme ──────────────────────────────────────────────
  var _themeInjected = false;
  function injectTheme() {
    if (_themeInjected) return;
    var doc = getDoc();
    if (!doc) return;
    var script = document.createElement('script');
    script.id = 'hermes-chat-theme';
    script.textContent = [
      '(function(){',
      '  function pvar(n,fb){try{var v=window.parent.document.documentElement.style.getPropertyValue(n);if(v&&(v=v.trim()))return v}catch(e){}return fb}',
      '  function ft(){',
      '    var r=document.documentElement,b=pvar("--background-base","#09090b"),m=pvar("--midground-base","#e2e2e2"),f=pvar("--foreground-base","#fafafa");',
      '    r.style.setProperty("--bg",b,"important");r.style.setProperty("--bg-1",b,"important");',
      '    r.style.setProperty("--bg-2",b,"important");r.style.setProperty("--sidebar",b,"important");',
      '    r.style.setProperty("--surface",b,"important");r.style.setProperty("--topbar-bg",b,"important");',
      '    r.style.setProperty("--text",m,"important");r.style.setProperty("--text-secondary",m,"important");',
      '    r.style.setProperty("--accent",m,"important");',
      '    r.style.setProperty("--accent-bg-strong","color-mix(in srgb,"+b+" 50%,"+m+" 50%)","important");',
      '    r.style.setProperty("--muted",m,"important");',
      '    r.style.setProperty("--border","rgba(255,255,255,0.08)","important");',
      '    r.style.setProperty("--accent-text",f,"important");',
      '  }',
      '  ft();',
      '  try{new MutationObserver(function(){ft()}).observe(window.parent.document.documentElement,{attributes:true,attributeFilter:["style"]})}catch(e){}',
      '  new MutationObserver(function(){ft()}).observe(document.documentElement,{attributes:true,attributeFilter:["style"]});',
      '  window.addEventListener("load",ft);window.addEventListener("pageshow",ft);',
      '})();',
    ].join('\n');
    doc.head.appendChild(script);
    _themeInjected = true;
  }

  // ── Overlays for sidebar & rightpanel (tap outside to close) ───
  var _overlayInjected = false;
  function injectOverlay() {
    if (_overlayInjected) return;
    var doc = getDoc();
    if (!doc) return;

    // Mobile overlay CSS
    var css = document.createElement('style');
    css.id = 'hermes-chat-overlay-css';
    css.textContent = [
      '.mobile-overlay { display: none !important; pointer-events: none !important; }',
      '.sidebar.mobile-open ~ .mobile-overlay,',
      '.rightpanel.mobile-open ~ .mobile-overlay,',
      '.mobile-overlay.visible { display: block !important; pointer-events: auto !important; }',
      '#hermes-rp-overlay { display:none; position:fixed; inset:0; z-index:199; background:transparent; }',
      '.rightpanel.mobile-open ~ #hermes-rp-overlay { display:block; }',
      '.sidebar-nav { display: none !important; }',
      '.panel-view.active .panel-head { display: none !important; }',
      // Recuperar espacio del sidebar-nav oculto y panel-head
      '.sidebar .panel-view, .panel-view.active { margin-left: 0 !important; }',
      '.session-list { padding-left: 8px !important; }',
      '.sidebar-search { padding-left: 12px !important; }',
    ].join('\n');
    doc.head.appendChild(css);

    // Rightpanel overlay element
    if (!doc.getElementById('hermes-rp-overlay')) {
      var rpOverlay = doc.createElement('div');
      rpOverlay.id = 'hermes-rp-overlay';
      rpOverlay.addEventListener('click', function () {
        var rp = doc.querySelector('.rightpanel');
        if (rp && rp.classList.contains('mobile-open')) {
          var w = doc.defaultView;
          if (typeof w.toggleWorkspacePanel === 'function') w.toggleWorkspacePanel(false);
          else if (typeof w.handleWorkspaceClose === 'function') w.handleWorkspaceClose();
        }
      });
      var layout = doc.querySelector('.layout');
      (layout || doc.body).appendChild(rpOverlay);
    }
    _overlayInjected = true;
  }

  // ── React component ─────────────────────────────────────────────
  function ChatApp() {
    var containerRef = useRef(null);
    var obsRef = useRef(null);

    useLayoutEffect(function () {
      setup();
      document.documentElement.classList.add('hermes-chat-active');

      if (_wrapper) {
        _wrapper.style.pointerEvents = 'auto';
        updatePosition();
      }

      return function () {
        try {
          if (_iframe && _iframe.contentWindow) {
            _savedPath = _iframe.contentWindow.location.pathname + _iframe.contentWindow.location.search;
          }
          var d = getDoc();
          if (d) {
            var m = d.querySelector('.messages-inner') || d.querySelector('.messages');
            if (m) _scrollPos = m.scrollTop;
          }
        } catch(e) {}
        document.documentElement.classList.remove('hermes-chat-active');
        if (_wrapper) {
          _wrapper.style.left = '-9999px';
          _wrapper.style.pointerEvents = 'none';
        }
      };
    }, []);

    // Swipe + observers (runs after iframe ready)
    useEffect(function () {
      if (!_ready) return;
      var doc = getDoc();
      if (!doc) return;
      var iframe = _iframe;

      // Touch swipe
      var tx = 0, ty = 0, ts = 0;
      function onTouchStart(e) { tx = e.touches[0].clientX; ty = e.touches[0].clientY; ts = Date.now(); }
      function onTouchEnd(e) {
        var dx = e.changedTouches[0].clientX - tx;
        var dy = Math.abs(e.changedTouches[0].clientY - ty);
        if (Date.now() - ts < 100 || dy > Math.abs(dx) * 0.7) return;
        var sidebar = doc.querySelector('aside.sidebar');
        if (!sidebar) return;
        var isOpen = sidebar.classList.contains('mobile-open');
        if (dx > 50 && tx > 20 && tx < 80 && !isOpen) {
          e.preventDefault();
          var w = iframe.contentWindow;
          if (typeof w.toggleMobileSidebar === 'function') w.toggleMobileSidebar();
          else if (typeof w.toggleSidebar === 'function') w.toggleSidebar(false);
        } else if (dx < -50 && isOpen) {
          e.preventDefault();
          if (typeof iframe.contentWindow.closeMobileSidebar === 'function') iframe.contentWindow.closeMobileSidebar();
        }
      }
      doc.addEventListener('touchstart', onTouchStart, { passive: true });
      doc.addEventListener('touchend', onTouchEnd, { passive: false });
      window.addEventListener('resize', updatePosition);

      return function () {
        doc.removeEventListener('touchstart', onTouchStart);
        doc.removeEventListener('touchend', onTouchEnd);
        window.removeEventListener('resize', updatePosition);
      };
    }, [_ready]);

    return h('div', { ref: containerRef, className: 'hermes-chat-plugin' });
  }

  PLUGINS.register('hermes-chat', ChatApp);
})();
