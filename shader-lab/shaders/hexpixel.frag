#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_amt;
uniform mediump float u_aspect;

void main() {
    float sq3 = 1.7320508;
    vec2 p = (v_texcoord - vec2(0.5)) * vec2(u_aspect, 1.0);
    float size = mix(0.11, 0.018, clamp(u_amt, 0.0, 1.0));
    vec2 q = p / size;
    vec2 a = vec2(floor(q.x + 0.5), floor(q.y / sq3 + 0.5) * sq3);
    vec2 b = vec2(floor(q.x) + 0.5, (floor(q.y / sq3) + 0.5) * sq3);
    float da = dot(q - a, q - a);
    float db = dot(q - b, q - b);
    float useA = step(da, db);
    vec2 c = mix(b, a, useA);
    float d = sqrt(mix(db, da, useA));
    vec2 uv = vec2(0.5) + c * size / vec2(u_aspect, 1.0);
    vec3 col = texture2D(tex, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
    col *= mix(1.0, 0.70, smoothstep(0.34, 0.50, d));
    gl_FragColor = vec4(col, 1.0);
}
