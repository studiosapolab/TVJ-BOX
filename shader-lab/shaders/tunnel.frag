#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_speed;
uniform mediump float u_scale;
uniform mediump float u_twist;
uniform mediump float u_tint;
uniform mediump float u_aspect;

vec2 tri(vec2 x) {
    return vec2(1.0) - abs(x - 2.0 * floor(x * 0.5) - vec2(1.0));
}

void main() {
    vec2 p = (v_texcoord - vec2(0.5)) * vec2(u_aspect, 1.0);
    float r = length(p) + 0.015;
    float a = atan(p.y, p.x);
    float z = u_scale / r;
    vec2 tuv = vec2(a * 0.15915 + u_twist * log(r) * 0.25 + u_time * 0.04 * u_speed,
                    z + u_time * 0.45 * u_speed);
    vec3 col = texture2D(tex, tri(tuv)).rgb;
    float ring = 0.5 + 0.5 * sin(z * 2.0 - u_time * 3.0 * u_speed);
    col *= mix(vec3(1.0), 0.55 + 0.9 * vec3(ring, 0.6, 1.0 - ring), clamp(0.45 * u_tint, 0.0, 1.0));
    col *= mix(0.15, 1.0, smoothstep(0.0, 0.30, r));
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
