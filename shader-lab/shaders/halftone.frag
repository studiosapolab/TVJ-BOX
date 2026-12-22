#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_size;
uniform mediump float u_angle;
uniform mediump float u_gain;
uniform mediump float u_amt;

// Halftone RGB: retini ruotati per canale, 1 solo tap sul video.
mat2 rot(float a) {
    float c = cos(a);
    float s = sin(a);
    return mat2(c, -s, s, c);
}

float dots(vec2 uv, float ang, float v, float sc) {
    vec2 g = rot(ang) * uv * sc;
    vec2 f = fract(g) - 0.5;
    float r = 0.62 * sqrt(clamp(v, 0.0, 1.0));
    return 1.0 - smoothstep(r - 0.09, r, length(f));
}

void main() {
    vec3 c = texture2D(tex, v_texcoord).rgb;
    float sc = mix(28.0, 120.0, clamp(u_size, 0.0, 1.0));
    float a = u_angle * 1.5708;
    float mR = dots(v_texcoord, a, c.r, sc);
    float mG = dots(v_texcoord, a + 0.52, c.g, sc);
    float mB = dots(v_texcoord, a + 1.05, c.b, sc);
    vec3 dotsCol = vec3(mR * max(c.r, 0.25), mG * max(c.g, 0.25), mB * max(c.b, 0.25)) * u_gain;
    vec3 col = mix(c, dotsCol + c * 0.04, clamp(u_amt, 0.0, 1.0));
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
