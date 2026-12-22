#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_speed;
uniform mediump float u_amt;
uniform mediump float u_blocks;
uniform mediump float u_chroma;

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

void main() {
    float blocks = 8.0 + floor(clamp(u_blocks, 0.0, 1.0) * 40.0 + 0.5);
    vec2 grid = vec2(blocks, blocks * 0.5625);
    vec2 cell = floor(v_texcoord * grid);
    float tt = mod(floor(u_time * 6.0 * u_speed), 64.0);
    float h1 = hash(cell + vec2(tt * 1.73, 0.0));
    float h2 = hash(cell * 1.31 + vec2(0.0, tt * 2.17));
    float active = step(1.0 - 0.55 * u_amt, h1);
    vec2 offs = (vec2(h1, h2) - vec2(0.5)) * vec2(0.30, 0.10) * active * u_amt;
    float band = floor(v_texcoord.y * 22.0);
    float hb = hash(vec2(band, tt * 0.37));
    float tear = step(0.90, hb) * (hb - 0.5) * 0.25 * u_amt;
    offs.x += tear;
    vec2 cuv = clamp(v_texcoord + offs, vec2(0.0), vec2(1.0));
    float sh = u_chroma * active * 0.035 * u_amt + abs(tear) * 0.3;
    vec3 col;
    col.r = texture2D(tex, clamp(cuv + vec2(sh, 0.0), vec2(0.0), vec2(1.0))).r;
    col.g = texture2D(tex, cuv).g;
    col.b = texture2D(tex, clamp(cuv - vec2(sh, 0.0), vec2(0.0), vec2(1.0))).b;
    gl_FragColor = vec4(col, 1.0);
}
