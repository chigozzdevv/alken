import { createMDX } from 'fumadocs-mdx/next';

const withMDX = createMDX();

/** @type {import('next').NextConfig} */
const config = {
  transpilePackages: ['@alken/ui'],
  output: 'export',
  assetPrefix: process.env.ALKEN_HOSTING === '1' ? '/docs' : '',
  reactStrictMode: true,
  devIndicators: false,
  agentRules: false,
};

export default withMDX(config);
