/* "Threads" background: animated signal lines drawn by a WebGL fragment shader.
   Our plain-WebGL take on the React Bits "Threads" background (React + OGL there): no library,
   one full-screen triangle, the GPU computes every pixel. The lines bend toward the mouse.
   Usage: <canvas class="threads" data-color="18,162,126"></canvas>  then Veillo.threads(canvas) */
(function () {
  var VERT = 'attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }';
  var FRAG = [
    'precision highp float;',
    'uniform vec2 res; uniform float t; uniform vec2 mouse; uniform vec3 col; uniform float amp;',
    'float hash(float n){ return fract(sin(n) * 43758.5453); }',
    'float noise(float x){ float i = floor(x); float f = fract(x); f = f*f*(3.0-2.0*f); return mix(hash(i), hash(i+1.0), f); }',
    'void main(){',
    '  vec2 uv = gl_FragCoord.xy / res;',
    '  float a = 0.0;',
    '  const int N = 26;',
    '  for (int i = 0; i < N; i++) {',
    '    float fi = float(i) / float(N);',
    '    float pull = exp(-pow((uv.x - mouse.x) * 3.2, 2.0)) * (mouse.y - 0.5) * 0.35;',
    '    float wave = (noise(uv.x * 2.2 + t * 0.18 + fi * 3.0) - 0.5) * amp * (0.35 + fi)',
    '               + sin(uv.x * 5.0 + t * 0.35 + fi * 6.0) * 0.035 * fi;',
    '    float y = 0.30 + fi * 0.42 + wave + pull * fi;',
    '    float w = 0.0011 + 0.0016 * fi;',
    '    float d = abs(uv.y - y);',
    '    float line = smoothstep(w * 2.6, 0.0, d);',
    '    float fade = smoothstep(0.0, 0.25, uv.x) * smoothstep(1.0, 0.7, uv.x);',
    '    a += line * (0.18 + 0.82 * fi) * fade;',
    '  }',
    '  a = clamp(a, 0.0, 1.0);',
    '  gl_FragColor = vec4(col * a, a);',
    '}'
  ].join('\n');

  function compile(gl, type, src) {
    var s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    return gl.getShaderParameter(s, gl.COMPILE_STATUS) ? s : null;
  }

  function threads(canvas) {
    var gl = canvas.getContext('webgl', { premultipliedAlpha: true, alpha: true, antialias: true });
    if (!gl) return;
    var vs = compile(gl, gl.VERTEX_SHADER, VERT), fs = compile(gl, gl.FRAGMENT_SHADER, FRAG);
    if (!vs || !fs) return;
    var prog = gl.createProgram();
    gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
    gl.useProgram(prog);
    var buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    var loc = gl.getAttribLocation(prog, 'p');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    var U = {};
    ['res', 't', 'mouse', 'col', 'amp'].forEach(function (n) { U[n] = gl.getUniformLocation(prog, n); });
    var rgb = (canvas.dataset.color || '18,162,126').split(',').map(function (x) { return +x / 255; });
    gl.uniform3f(U.col, rgb[0], rgb[1], rgb[2]);
    gl.uniform1f(U.amp, parseFloat(canvas.dataset.amp || '0.55'));
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

    var mouse = [0.5, 0.5], target = [0.5, 0.5];
    canvas.parentElement.addEventListener('pointermove', function (e) {
      var r = canvas.getBoundingClientRect();
      target = [(e.clientX - r.left) / r.width, 1 - (e.clientY - r.top) / r.height];
    });
    canvas.parentElement.addEventListener('pointerleave', function () { target = [0.5, 0.5]; });

    function resize() {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = canvas.clientWidth * dpr;
      canvas.height = canvas.clientHeight * dpr;
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(U.res, canvas.width, canvas.height);
    }
    resize();
    window.addEventListener('resize', resize);

    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var visible = true, t0 = performance.now();
    if ('IntersectionObserver' in window) {
      new IntersectionObserver(function (es) { visible = es[0].isIntersecting; }).observe(canvas);
    }
    function frame(now) {
      if (visible) {
        mouse[0] += (target[0] - mouse[0]) * 0.05;
        mouse[1] += (target[1] - mouse[1]) * 0.05;
        gl.uniform1f(U.t, reduce ? 4.0 : (now - t0) / 1000);
        gl.uniform2f(U.mouse, mouse[0], mouse[1]);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      }
      if (!reduce) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  window.Veillo = window.Veillo || {};
  window.Veillo.threads = threads;
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('canvas.threads').forEach(threads);
  });
})();
