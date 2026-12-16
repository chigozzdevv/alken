import { createMDX } from 'fumadocs-mdx/next';

const withMDX = createMDX();

/** @type {import('next').NextConfig} */
const config = {
  transpilePackages: ['@alken/ui'],
  output: 'export',
  reactStrictMode: true,
  devIndicators: false,
  agentRules: false,
};

export default withMDX(config);
