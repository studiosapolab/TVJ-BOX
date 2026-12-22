#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_speed;
uniform mediump float u_amt;

void main() {
    vec2 uv = v_texcoord;
    float w1 = sin(uv.y * 34.0 + u_time * 3.0 * u_speed) * 0.5 + sin(uv.y * 57.0 - u_time * 2.1 * u_speed) * 0.25;
    uv.x += 0.012 * u_amt * w1;
    uv.y += 0.006 * u_amt * sin(uv.x * 21.0 + u_time * 2.6 * u_speed);
    vec2 cuv = clamp(uv, vec2(0.0), vec2(1.0));
    float sh = 0.004 * clamp(u_amt, 0.0, 1.5);
    vec3 col;
    col.r = texture2D(tex, clamp(cuv + vec2(sh, 0.0), vec2(0.0), vec2(1.0))).r;
    col.g = texture2D(tex, cuv).g;
    col.b = texture2D(tex, clamp(cuv - vec2(sh, 0.0), vec2(0.0), vec2(1.0))).b;
    col *= 0.92 + 0.08 * u_amt * w1;
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
