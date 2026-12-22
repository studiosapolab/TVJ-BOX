#version 100
precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_amt;

void main() {
    vec4 color = texture2D(tex, v_texcoord);
    float amt = clamp(u_amt, 0.0, 1.0);
    float levels = mix(8.0, 3.0, amt);
    vec3 q = floor(color.rgb * levels) / levels;
    gl_FragColor = vec4(q, color.a);
}
