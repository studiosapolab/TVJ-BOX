#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_amt;
uniform mediump float u_thick;
uniform mediump float u_gain;
uniform mediump float u_thresh;
uniform mediump float u_hue;

float luma(vec2 uv) {
    return dot(texture2D(tex, clamp(uv, vec2(0.0), vec2(1.0))).rgb, vec3(0.299, 0.587, 0.114));
}

void main() {
    vec2 o = vec2(u_thick / 400.0, u_thick / 225.0);
    float a = luma(v_texcoord + o);
    float b = luma(v_texcoord + vec2(-o.x, o.y));
    float c = luma(v_texcoord + vec2(o.x, -o.y));
    float d = luma(v_texcoord - o);
    float g = abs(a - d) + abs(b - c);
    float e = smoothstep(u_thresh, u_thresh + 0.18, g * u_gain * 0.25);
    vec3 neon = 0.5 + 0.5 * cos(6.28318 * (u_hue + vec3(0.0, 0.33, 0.67)));
    vec3 base = texture2D(tex, v_texcoord).rgb;
    vec3 col = mix(base * 0.18 + base * base * 0.25, neon * vec3(1.25, 1.15, 1.3), e);
    gl_FragColor = vec4(mix(base, col, clamp(u_amt, 0.0, 1.0)), 1.0);
}
