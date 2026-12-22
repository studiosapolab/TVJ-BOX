#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_amt;
uniform mediump float u_levels;
uniform mediump float u_tint;

float bayer2(vec2 a) {
    a = floor(a);
    return fract(a.x * 0.5 + a.y * a.y * 0.75);
}

float bayer4(vec2 p) {
    return bayer2(0.5 * p) * 0.25 + bayer2(p);
}

void main() {
    vec3 src = texture2D(tex, v_texcoord).rgb;
    float lum = dot(src, vec3(0.299, 0.587, 0.114));
    float thr = bayer4(gl_FragCoord.xy);
    float lv = max(2.0, floor(u_levels + 0.5));
    float q = floor(lum * (lv - 1.0) + thr) / (lv - 1.0);
    vec3 duo = mix(vec3(0.02, 0.03, 0.10), vec3(1.0, 0.72, 0.28), q);
    vec3 col = mix(vec3(q), duo, clamp(u_tint, 0.0, 1.0));
    gl_FragColor = vec4(mix(src, col, clamp(u_amt, 0.0, 1.0)), 1.0);
}
