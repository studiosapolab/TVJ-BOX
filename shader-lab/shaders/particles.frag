#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_pulse;
uniform mediump float u_density;
uniform mediump float u_size;
uniform mediump float u_speed;
uniform mediump float u_amt;
uniform mediump float u_aspect;

// Particellare: 2 strati di particelle luminose che orbitano nelle celle,
// colorate dal video nel punto della cella (2 tap totali).
float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43.5453);
}

vec2 hash2(vec2 p) {
    return vec2(hash(p), hash(p + vec2(37.31, 17.77)));
}

vec3 partLayer(vec2 uv, float n, float seed, float t, float size, float pulse) {
    vec2 p = uv * vec2(u_aspect, 1.0) * n;
    vec2 id = floor(p);
    vec2 f = fract(p) - 0.5;
    vec2 h = hash2(id + vec2(seed, seed * 1.73));
    float sp = 0.6 + 1.2 * h.y;
    vec2 c = 0.30 * vec2(sin(t * sp + h.x * 6.2831), cos(t * sp + h.y * 6.2831));
    float d = length(f - c);
    float r = (0.05 + 0.11 * h.x) * size * pulse;
    float core = 1.0 - smoothstep(0.0, r, d);
    float glow = 1.0 / (1.0 + d * d * 220.0 / (size * size));
    glow *= glow * 0.55;
    vec2 suv = tri((id + 0.5) / (n * vec2(u_aspect, 1.0)));
    vec3 col = texture2D(tex, suv).rgb;
    float tw = 0.55 + 0.45 * sin(t * (2.0 + 4.0 * h.y) + h.x * 6.2831);
    return col * (core + glow) * tw;
}

void main() {
    float t = u_time * u_speed;
    float pulse = 1.0 + u_pulse * 0.6;
    float n = mix(3.0, 16.0, clamp(u_density, 0.0, 1.0));
    float sz = clamp(u_size, 0.2, 2.0);
    vec3 orig = texture2D(tex, v_texcoord).rgb;
    vec3 parts = vec3(0.0);
    parts += partLayer(v_texcoord, n, 0.0, t, sz, pulse);
    parts += partLayer(v_texcoord, n * 1.9, 11.3, t * 1.2, sz * 0.85, pulse) * 0.8;
    vec3 col = orig * 0.22 + parts * 1.7 + orig * 0.10;
    col = mix(orig, col, clamp(u_amt, 0.0, 1.0));
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}