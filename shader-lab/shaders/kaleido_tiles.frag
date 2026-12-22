#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_sectors;
uniform mediump float u_zoom;
uniform mediump float u_spin;
uniform mediump float u_amt;
uniform mediump float u_aspect;

vec2 tri(vec2 x) {
    return vec2(1.0) - abs(x - 2.0 * floor(x * 0.5) - vec2(1.0));
}

void main() {
    vec2 p = (v_texcoord - vec2(0.5)) * vec2(u_aspect, 1.0);
    float r = length(p);
    float a = atan(p.y, p.x) + u_spin * u_time * 0.35;
    float n = max(2.0, floor(u_sectors + 0.5));
    float sec = 6.28318 / n;
    a = mod(a + 12.56636 + sec * 0.5, sec) - sec * 0.5;
    a = abs(a);
    float zoom = 1.0 + 0.30 * u_amt * sin(u_time * 2.0);
    vec2 q = vec2(cos(a), sin(a)) * r * u_zoom * zoom;
    vec2 uv = tri(vec2(0.5) + q);
    vec3 col = texture2D(tex, uv).rgb;
    gl_FragColor = vec4(col, 1.0);
}
