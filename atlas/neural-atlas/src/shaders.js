// Deliberately work in display RGB throughout this unlit scene. Surface light,
// travelling pulses and the three bloom scales are composed in the last pass.
export const plateVertex = /* glsl */ `
  varying vec2 vUV;
  varying vec3 normalView;
  varying vec3 local;
  void main() {
    vUV = uv;
    local = position;
    normalView = normalMatrix * normal;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.);
  }
`
export const plateFragment = /* glsl */ `
  uniform vec3 tint;
  uniform float intensity, highlight, energy, time, side;
  uniform vec2 cells;
  uniform sampler2D grid;
  varying vec2 vUV;
  varying vec3 normalView;
  varying vec3 local;
  void main() {
    vec2 uv = vUV;
    vec2 edge = min(uv, 1. - uv) / max(fwidth(uv), vec2(.00001));
    float dist = min(edge.x, edge.y);
    float outline = 1. - smoothstep(.0, 1.25, dist);
    if (side > .5) {
      vec2 longEdge = abs(local.z) > .499 ? vec2(1., 0.) : vec2(0., 1.);
      float shine = (.44 + .42 * abs(normalView.y)) + .12 * sin(uv.y * 46.);
      gl_FragColor = vec4(tint * (shine + energy * .47 + highlight * .5) + vec3(.1*outline),
        min(.99, (.70 + .25*outline)*intensity + .15*highlight));
      return;
    }
    vec2 pixel = uv * cells;
    vec2 index = floor(pixel);
    vec2 f = fract(pixel) - .5;
    vec4 datum = texture2D(grid, (index + .5) / cells);
    float strength = datum.r;
    float channel = datum.g;
    float rand = datum.b;
    float activeCell = datum.a;
    vec2 fw = min(fwidth(pixel), vec2(.9));
    float d = length(f * vec2(.93, 1.));
    float aa = max(fw.x, fw.y);
    float speck = 1. - smoothstep(.22 - aa*.34, .24 + aa*.43, d);
    float hot = smoothstep(.55, .97, strength);
    float glow = (.54 - d) * .52;
    float flicker = .90 + .1 * sin(time * 2.7 + rand * 82.);
    float light = (.15 + .83 * pow(strength, 1.6)) * flicker;
    float row = smoothstep(.48, .49, abs(f.y));
    float column = smoothstep(.47, .5, abs(f.x));
    float edgeLight = .16 * exp(-dist*.15);
    vec3 c = tint * (.075 + .12*strength + .06*channel + .03*(column+row) + edgeLight);
    c += tint * (speck + max(0., glow)) * light * 1.1;
    c += vec3(.5) * speck * hot * hot;
    c += (tint + .18) * outline * .91;
    c += (energy*.27 + highlight*.34) * (tint * (.44+speck) + vec3(.5*outline));
    c += activeCell * (.32+speck) * vec3(1., .86, .54);
    float alpha = (.7 + .14*strength + .16*outline) * intensity + .26 * highlight;
    gl_FragColor = vec4(c, min(.99, alpha));
  }
`

export const wireVertex = /* glsl */ `
  attribute vec4 color;
  attribute float moment;
  uniform float phase, playing, density;
  varying vec4 vColor;
  void main() {
    float current = playing * exp(-pow(abs(moment - phase)*23., 2.));
    vColor = vec4(color.rgb + .18 * current, color.a * density * (1. + current * 1.75));
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.);
  }
`
export const wireFragment = /* glsl */ `
  varying vec4 vColor;
  void main() { gl_FragColor = vColor; }
`

export const dotVertex = /* glsl */ `
  attribute vec4 color;
  attribute vec3 control1, control2, end;
  attribute vec3 finish;
  attribute vec4 motion;
  attribute vec2 rangeT;
  uniform float time, phase, playing, pScale;
  varying vec4 vColor;
  varying float isHalo;
  void main() {
    vec3 p = position;
    float power = color.a;
    vec3 shade = color.rgb;
    float size = motion.x;
    if (motion.y > 0.) {
      float t = fract(motion.z + time * motion.y);
      float u = 1. - t;
      p = u*u*u*position + 3.*u*u*t*control1 + 3.*t*t*u*control2 + t*t*t*end;
      float m = mix(rangeT.x, rangeT.y, t);
      float flash = playing * exp(-pow(abs(m-phase)*20., 2.));
      power *= (.64 + .34*sin(t*3.14159) + .8*flash);
      size *= 1. + .45*flash;
      shade = mix(shade, finish, t);
    } else {
      power *= .92+.08*sin(time * 1.9 + motion.z * 6.28);
    }
    isHalo = motion.w;
    vColor = vec4(shade, power);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.);
    gl_PointSize = max(1., size * pScale);
  }
`
export const dotFragment = /* glsl */ `
  varying vec4 vColor;
  varying float isHalo;
  void main() {
    float r = length(gl_PointCoord-.5)*2.;
    if (r > 1.) discard;
    vec3 c = vColor.rgb;
    float a;
    if (isHalo > .5) {
      a = max(0., exp(-5.*r*r)-.007);
    } else {
      a = 1.-smoothstep(.22, 1., r);
      c += vec3(.48)*(1.-smoothstep(.0, .5, r));
    }
    gl_FragColor = vec4(c, a*vColor.a);
  }
`
export const screenVertex = /* glsl */ `
  varying vec2 coord;
  void main() {
    coord = uv;
    gl_Position = vec4(position.xy, 0., 1.);
  }
`
export const reduceFragment = /* glsl */ `
  varying vec2 coord;
  uniform sampler2D source;
  uniform vec2 pixel;
  uniform float first;
  vec3 tap(vec2 offset) {
    vec3 c = texture2D(source, coord+offset*pixel).rgb;
    return mix(c, c*c, first);
  }
  void main() {
    vec3 c = tap(vec2(0.))*.2;
    c += (tap(vec2(-1., -1.))+tap(vec2(1., -1.))+tap(vec2(-1.,1.))+tap(vec2(1.,1.)))*.13;
    c += (tap(vec2(2.,0.))+tap(vec2(-2.,0.))+tap(vec2(0.,-2.))+tap(vec2(0.,2.)))*.07;
    gl_FragColor = vec4(c, 1.);
  }
`
export const compositeFragment = /* glsl */ `
  varying vec2 coord;
  uniform sampler2D sharp, blur1, blur2, blur3;
  void main() {
    vec3 c = texture2D(sharp,coord).rgb;
    vec3 glow = texture2D(blur1,coord).rgb*.36
              + texture2D(blur2,coord).rgb*.54
              + texture2D(blur3,coord).rgb*.77;
    gl_FragColor = vec4(c + glow * (1.-.7*c), 1.);
  }
`
