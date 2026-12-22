#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_pulse;
uniform mediump float u_speed;
uniform mediump float u_amt;
uniform mediump float u_glow;
uniform mediump float u_hue;
uniform mediump float u_aspect;

// Plasma liquido neon: campo procedurale che distorce il video e aggiunge
// una palette arcobaleno modulata dalla luminanza (1 tap).
void main() {
    vec2 p = (v_texcoord - 0.5) * vec2(u_aspect, 1.0);
    float t = u_time * u_speed;
    float w = sin(p.x * 6.0 + t) + sin(p.y * 7.0 - t * 1.3)
            + sin((p.x + p.y) * 5.0 + t * 0.7) + sin(length(p) * 11.0 - t * 2.1);
    float amt = clamp(u_amt, 0.0, 2.0);
    vec2 uv = v_texcoord + vec2(sin(w * 1.3 + t), cos(w * 1.1 - t)) * 0.018 * amt;
    uv = clamp(uv, vec2(0.0), vec2(1.0));
    vec3 src = texture2D(tex, uv).rgb;
    float lum = dot(src, vec3(0.299, 0.587, 0.114));
    float k = 0.5 + 0.5 * sin(w * 1.4 + u_time * 0.9);
    vec3 pal = 0.5 + 0.5 * cos(6.2831 * (k + u_hue + vec3(0.0, 0.33, 0.67)));
    float pl = 1.0 + 0.8 * u_pulse;
    vec3 col = src * (0.65 + 0.5 * k);
    col += pal * (0.20 + 0.55 * lum) * u_glow * pl;
    col *= 0.82 + 0.36 * k;
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
