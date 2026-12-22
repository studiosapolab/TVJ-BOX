#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_amt;
uniform mediump float u_contrast;
uniform mediump float u_pulse;

void main() {
    vec3 src = texture2D(tex, v_texcoord).rgb;
    float lum = dot(src, vec3(0.299, 0.587, 0.114));
    float t = clamp((lum - 0.5) * u_contrast + 0.5, 0.0, 1.0);
    vec3 col = vec3(0.02, 0.0, 0.08);
    col = mix(col, vec3(0.25, 0.0, 0.55), smoothstep(0.0, 0.22, t));
    col = mix(col, vec3(0.85, 0.10, 0.35), smoothstep(0.22, 0.45, t));
    col = mix(col, vec3(1.0, 0.45, 0.05), smoothstep(0.45, 0.68, t));
    col = mix(col, vec3(1.0, 0.95, 0.55), smoothstep(0.68, 0.88, t));
    col = mix(col, vec3(1.0, 1.0, 1.0), smoothstep(0.88, 1.0, t));
    col *= 0.92 + 0.12 * u_pulse;
    gl_FragColor = vec4(mix(src, col, clamp(u_amt, 0.0, 1.0)), 1.0);
}
