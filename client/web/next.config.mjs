const network = process.env.ALKEN_NETWORK_ORIGIN || 'https://alken.144-91-113-54.sslip.io';

export default {
  ...(process.env.ALKEN_STANDALONE === '1' && { output: 'standalone' }),
  devIndicators: false,
  env: { ALKEN_NETWORK_ORIGIN: network },
  transpilePackages: ['@alken/ui'],
  async rewrites() {
    return [{ source: '/network/status.json', destination: network + '/status.json' }];
  },
  async redirects() {
    return [
      { source: '/network', destination: '/network/index.html', permanent: false },
      { source: '/leaderboard', destination: '/network/index.html#leaderboard', permanent: false },
    ];
  },
};
